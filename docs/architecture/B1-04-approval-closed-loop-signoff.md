# B1-04 L2 工具审批闭环设计签字

> 状态：架构师设计签字（后端 B1-04 实现前置）
> 日期：2026-12-15
> 范围：仅 L2（`RiskLevel.EXTERNAL_OR_IRREVERSIBLE`）。L3（`FINANCIAL_OR_SECURITY`）语义保持不变：仍由授权人直接执行，不因审批记录自动放行。
> 关联：[人工审批生命周期与安全执行集成](人工审批生命周期与安全执行集成.md)、[tool-gateway-execution-contract.md](tool-gateway-execution-contract.md)、[Run运行快照与外部副作用幂等实现说明.md](Run运行快照与外部副作用幂等实现说明.md)

## 0. 签字结论

**设计通过，作为后端 B1-04 实现的前置签字。** 实现必须满足本文第 3～7 节的约束；未满足的项不得以“已接通审批”对外声明。

签字基于以下现状事实：

- 审批领域模型已存在：`agent_platform/approval/policy.py:16-20` 定义 L0～L3；`service.py:47-67` 创建审批；`service.py:92-125` 校验 action_hash；`approval/postgres.py:17-38` 原子消费一次性审批。
- 网关已做到“没有审批就拒绝”：`agent_platform/tools/gateway.py:312-339`。但拒绝后**不会创建审批、也不会暂停任务**，只抛 `ToolExecutionDenied`。
- 任务/运行已有可暂停的持久化状态：`runtime/lifecycle.py:29-36`、`140-153`；`storage/postgres/028_task_center_interventions.sql:13` 的 `platform_tasks.status` 已包含 `paused`。
- 现有本地执行链存在绕过网关的路径：`deploy/local_runtime.py:853-864` 直接从 `REGISTRY_TOOL_HANDLERS` 取 handler 执行，未经过 `SupervisedToolGateway`。B1-04 若不收口此路径，审批闭环只对部分入口生效。

## 1. 目标与非目标

### 1.1 目标

L2 工具在执行链中命中时：

1. 由**可信执行层**（不是模型、不是工具 handler）创建审批记录；
2. 暂停任务与 Run，保存可恢复检查点；
3. 审批人批准后，用同一 `approval_id`、同一动作摘要重试该次工具调用；
4. 拒绝、撤回或过期时，任务失败，工具不执行；
5. 全链路租户隔离、一次性消费、可审计、可重放读取。

### 1.2 非目标

- 不改变 L3 的“人工直接执行”语义（`policy.py:74-78`）。
- 不允许审批通过后绕过 `SupervisedToolGateway` 直接调用 handler。
- 不做审批降级执行。L2 超时一律拒绝；`approval/timeouts.py:126-156` 的 DOWNGRADE 分支不得用于 L2 财务/身份工具。
- 不在本轮实现审批工作流的可视化编排。

## 2. 审批状态机

### 2.1 审批记录状态

```mermaid
stateDiagram-v2
    [*] --> pending: 执行链创建
    pending --> approved: 审批人批准
    pending --> rejected: 审批人拒绝
    pending --> revoked: 申请人/授权管理员撤回
    pending --> expired: TTL 到期
    approved --> consumed: 网关原子消费并执行
    approved --> expired: 批准后未消费且 TTL 到期
    rejected --> [*]
    revoked --> [*]
    expired --> [*]
    consumed --> [*]
```

约束：

| 迁移 | 触发者 | 原子条件 | 结果 |
|---|---|---|---|
| pending → approved | 审批人 | `status='pending' AND expires_at>now() AND requested_by<>approver` | 可被消费一次 |
| pending → rejected | 审批人 | 同上 | 任务失败，工具不执行 |
| pending → revoked | 申请人或授权管理员 | `status='pending' AND expires_at>now()` | 任务失败 |
| pending → expired | 超时清扫器 | `status='pending' AND expires_at<=now()` | 任务失败 |
| approved → consumed | 网关 `ApprovalVerifier.consume` | `status='approved' AND action_hash=? AND policy_version=? AND expires_at>now()` | 仅一次成功 |
| approved → expired | 超时清扫器 | `status='approved' AND expires_at<=now() AND consumed_at IS NULL` | 任务失败 |

终态为 `rejected/revoked/expired/consumed`，不得再迁移。同一审批的重复批准请求按幂等读取处理，不产生第二次状态变更。

### 2.2 任务状态

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: worker 领取
    running --> paused: L2 工具需要审批
    paused --> running: 审批通过并恢复
    paused --> failed: 拒绝/撤回/过期
    paused --> cancelling: 人工取消
    running --> succeeded
    running --> failed
    cancelling --> cancelled
```

要求：

- `paused` 只能由“等待审批”或人工暂停进入；`failed` 必须带 `failure_code`。
- 取消优先于审批：任务进入 `cancelling/cancelled` 后，后续批准不得恢复该任务。
- 任务状态更新必须使用 CAS（`WHERE status=? AND run_id=?`），不得覆盖并发取消。

### 2.3 Run 状态

现有 `RunStatus` 为 `queued/running/paused/cancelling/succeeded/failed/cancelled/timed_out/interrupted`（`runtime/lifecycle.py:29-36`）。本设计使用：

- `running → paused`：写入持久化 checkpoint 后暂停；`lifecycle.py:140-153` 已要求 checkpoint。
- `paused → interrupted`：`request_resume`（`lifecycle.py:154-163`）。
- `interrupted → running`：worker 通过 `recover` 恢复。
- `paused → failed`：**当前 `_ALLOWED` 不允许**（`lifecycle.py:35` 只允许 `RUNNING/CANCELLED/INTERRUPTED`）。实现必须二选一并在 PR 说明：
  1. 增加受控迁移 `PAUSED → FAILED`，仅允许审批拒绝/过期路径调用；或
  2. 走 `PAUSED → INTERRUPTED → FAILED`，并保证不自动恢复。
- `paused → cancelled`：人工取消。

## 3. 执行链位置（必须）

审批必须在**可信执行层**创建，不能在模型工具调用循环里由模型参数决定。推荐边界：

```text
Run 执行器
  └─ SupervisedToolGateway.call(...)
       ├─ 资源解析 / 角色 / 输入 schema / 资源授权
       ├─ 幂等 claim
       ├─ policy.evaluate(...)
       │    ├─ allowed -> 执行
       │    └─ requires_approval 且 risk==L2 -> 抛 ToolApprovalRequired(可信字段)
       └─ 审计
  └─ 执行器捕获 ToolApprovalRequired
       ├─ 创建/复用审批（幂等键 tenant+run_id+call_id）
       ├─ 写 run event
       ├─ 暂停 Run（checkpoint）与 Task
       └─ 返回“等待审批”
```

实现约束：

1. `ToolApprovalRequired` 必须由网关计算并携带 `action/resource/action_digest/risk_level/policy_version`，执行器不得自行拼接或接受模型提供的摘要。
2. L3 仍按 `policy.py:74-78` 直接拒绝，不创建审批、不暂停；不得因 B1-04 改变 L3 行为。
3. `deploy/local_runtime.py:853-864` 的直连 handler 路径必须收口到网关，或在同一入口前置等价的审批检查；否则不得声称闭环完成。
4. 审批创建与任务暂停应在同一数据库事务内完成；任一失败则整体失败，Run 不得继续执行。

## 4. 幂等要求

| 场景 | 幂等键 | 行为 |
|---|---|---|
| 创建审批 | `(tenant_id, run_id, call_id)` 唯一 | 已存在且 `pending/approved` 时复用；已 `rejected/expired/revoked/consumed` 时返回原失败，不新建 |
| 审批消费 | 审批主键 + `action_hash` + `policy_version` | 条件更新，仅一次成功；第二次返回 false |
| 工具副作用 | `(tenant_id, run_id, call_id)`（现有 `ToolEffectStore`） | `succeeded` 直接回放；`retryable` 才允许重试 |
| 恢复执行 | `run_id + approval_id` | 同一审批只能恢复一次；重复 resume 为 no-op |
| 决策请求 | `approval_id + approved 值` | 相同决策重放返回 200 与当前状态；不同决策返回 409 |
| 超时清扫 | `approval_id` + 状态条件 | 与批准并发时只有一方成功；失败方读取终态 |

补充：

- 一个审批只对应一次执行尝试。工具 handler 已消费审批后若失败，重试必须重新走审批，不得复用旧 `approval_id`。
- 审批记录必须绑定 `call_id`；人工发起的审批允许 `call_id IS NULL`，执行链创建的审批不允许为空。
- 恢复时必须执行**审批时记录的那一次工具调用**（`call_id`、`tool_name`、参数摘要），不得重新让模型生成工具调用。建议把 `pending_tool_call` 写入 Run checkpoint 或等价的持久化结构。

## 5. 审计要求

### 5.1 必写事件

| 事件 | 写入时机 | outcome |
|---|---|---|
| `approval.request` | 创建审批 | `started` |
| `approval.approve` / `approval.reject` | 决策成功 | `succeeded` / `denied` |
| `approval.revoke` | 撤回成功 | `succeeded` |
| `approval.expire` | 清扫器置过期 | `failed` |
| `approval.consume` | 网关消费成功 | `succeeded` |
| 工具调用 | 现有 `started/succeeded/failed/denied` | 不变 |
| `run.approval.required` | 暂停 Run | 事件 |
| `run.approval.granted` / `rejected` / `expired` | 恢复或失败 | 事件 |
| `task.approval.paused` / `resumed` / `failed` | 任务状态变更 | 事件 |

### 5.2 字段与红线

- 每条审计必须含：`tenant_id`、`actor_id`、`action`、`resource`、`action_digest`、`outcome`、`run_id`、`task_id`、`detail`。
- `action_digest` 必须由服务端按 `ActionRequest.digest()` 计算（`policy.py:31-45`），绑定 actor、action、resource、parameters。
- 参数快照必须脱敏（密钥、token、密码、身份证、银行卡等），只存可审计摘要与脱敏值。
- 审计写入失败必须阻止执行；不得吞异常（现有网关写前审计已 fail-closed，`gateway.py:341-351`）。
- 审批与审计均按租户隔离；跨租户读取返回 404，不泄露存在性。

## 6. 前后端接口约定

### 6.1 数据模型变更（B1-04 实现迁移）

新增迁移（下一个可用号 `111`，需附 `.sha256`）：

```sql
ALTER TABLE platform_approvals
    ADD COLUMN IF NOT EXISTS task_id uuid,
    ADD COLUMN IF NOT EXISTS call_id text,
    ADD COLUMN IF NOT EXISTS reason text,
    ADD COLUMN IF NOT EXISTS decided_reason text,
    ADD COLUMN IF NOT EXISTS requested_via text NOT NULL DEFAULT 'human'
        CHECK (requested_via IN ('human','agent'));
CREATE UNIQUE INDEX IF NOT EXISTS uq_platform_approvals_call
    ON platform_approvals (tenant_id, run_id, call_id)
    WHERE call_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_platform_approvals_run
    ON platform_approvals (tenant_id, run_id, status);
CREATE INDEX IF NOT EXISTS idx_platform_approvals_task
    ON platform_approvals (tenant_id, task_id, status);
```

现有 `platform_approvals` 字段与约束见 `001_platform_core.sql:107-126`、`018_approval_revocation.sql:3-15`、`063_approval_policy_version.sql`。`risk_level` 约束已是 2～3。

### 6.2 HTTP API

统一前缀：`/api/platform/v1`。身份取认证主体，不接受客户端传 `tenant_id`/`requested_by`/`decided_by`。

#### GET `/approvals?status=&run_id=&task_id=&limit=`

- `status` 默认 `pending`；允许 `pending/approved/rejected/revoked/expired/consumed`。
- `limit` 1～200。
- 仅返回调用者有权审批或自己发起的记录。
- 响应：

```json
{
  "items": [
    {
      "approval_id": "uuid",
      "run_id": "uuid",
      "task_id": "uuid",
      "call_id": "call-123",
      "action": "ledger_add_entry",
      "resource": "ledger:main",
      "risk_level": 2,
      "status": "pending",
      "requested_by": "user-1",
      "requested_via": "agent",
      "expires_at": "2026-12-15T13:00:00+00:00"
    }
  ]
}
```

#### GET `/approvals/{approval_id}`

在现有字段（`api/approvals.py:88-94`）上增加：

- `task_id`、`call_id`、`requested_via`、`reason`
- `parameters_snapshot`：脱敏后的只读快照；无权限或含敏感值时返回 `null`
- `decision`：`{decided_by, decided_at, decided_reason}`
- `execution`：`{state: "waiting_approval|resuming|running|succeeded|failed", failure_code}`

现有前端已调用该路径（`frontend/src/features/approvals/ApprovalDetailPage.tsx:10-21`），新增字段保持向后兼容。

#### POST `/approvals/{approval_id}/decision`

请求：

```json
{ "approved": true, "reason": "确认这笔支出", "expected_status": "pending" }
```

响应：

```json
{
  "approval_id": "uuid",
  "status": "approved",
  "run_id": "uuid",
  "task_id": "uuid",
  "resume": { "accepted": true, "reason": "resume_requested" }
}
```

语义：

- 批准成功后，服务端负责触发恢复（同一 Run，带 `approval_id` 重试记录的工具调用），**前端不调用工具、不调用内部执行接口**。
- `resume.accepted=false` 时，前端展示“恢复未启动”并提供重试按钮，调用现有 `POST /runs/{run_id}/resume`；仍不得直接重试工具。
- 相同决策重放返回 200；不同决策或已过期返回 409。
- 拒绝时 `resume` 为 `{accepted:false, reason:"rejected"}`，任务进入失败。

#### POST `/approvals/{approval_id}/revoke`

保持现有路径（`api/approvals.py:121-139`）。撤回后任务失败，Run 不得恢复。

#### 失败码

| failure_code | 含义 | 任务终态 |
|---|---|---|
| `approval_rejected` | 审批人拒绝 | failed |
| `approval_revoked` | 申请人/管理员撤回 | failed |
| `approval_expired` | TTL 到期 | failed |
| `approval_resume_failed` | 已批准但恢复失败 | paused（可重试）或 failed（不可恢复） |
| `approval_consumed_elsewhere` | 审批被其他 run 消费 | failed |

### 6.3 前端行为

- 审批详情展示：动作、资源、风险、申请人、Run/Task 链接、过期时间、脱敏参数快照、摘要。
- 待审批列表默认 pending；新增 `approved/rejected/expired` 历史筛选。
- 批准后轮询详情，状态到 `running/succeeded/failed` 停止；不伪造“已执行”。
- 拒绝必须填原因（可选但建议必填），不能本地直接改状态。
- 过期项只读，不显示批准按钮。
- 权限启用模式下，403 与 404 语义按 `docs/frontend/route-contract.md` 执行；前端隐藏不构成安全边界。

## 7. 超时与并发

- TTL 默认 15 分钟，最大 24 小时（`ApprovalService.request`，`service.py:53-54`）。
- 清扫器使用 `ApprovalTimeoutCoordinator.process`（`timeouts.py:93-107`），L2 规则固定 `DENY`；不得配置 `DOWNGRADE`。
- 批准与清扫并发：数据库条件更新只有一方成功；失败方返回 409 并读取终态。
- 恢复与取消并发：任务/Run CAS 保护；取消优先，批准后不再恢复。
- worker 崩溃：`PAUSED` 不会被自动恢复（`lifecycle.py:182-183`），必须由批准动作显式触发。

## 8. 验收标准（后端 B1-04 完成定义）

1. L2 工具无审批调用：创建 1 条审批、Run 变 `paused`、Task 变 `paused`、返回等待审批，不执行 handler。
2. 批准后：同一 `call_id` 的工具调用执行一次；审批变 `consumed`；Run/Task 恢复并最终成功；`platform_tool_audit` 有完整事件。
3. 拒绝/撤回/过期：handler 从未执行；Task 失败；failure_code 正确；Run 不自动恢复。
4. 重复批准、重复恢复、重复清扫：不产生第二次副作用。
5. 参数被篡改、跨 run 复用审批、跨租户读取：全部拒绝并审计。
6. L3 工具：行为与改造前一致，仍为人工直接执行。
7. 上述用例至少覆盖 `tests/test_approval_service.py`、`tests/test_tool_gateway.py`、`tests/test_issue_29_a_29_02_pause_modify_resume.py` 的等价场景；新增测试需登记到 ruff 白名单（C2 口径见 [C2 文档](../quality/C2-ruff-gate-conclusion.md)）。

## 9. 实现前置条件（签字附带）

- [ ] 后端确认 `deploy/local_runtime.py` 直连 handler 路径纳入网关或等价审批检查。
- [ ] 后端确认 `PAUSED → FAILED` 的实现方式（新增受控迁移或经 `INTERRUPTED`）。
- [ ] 后端确认 `pending_tool_call` 的持久化位置（Run checkpoint 或独立表），保证恢复执行原调用。
- [ ] 前端确认审批详情新增字段的展示与空值策略。
- [ ] 安全/测试确认参数脱敏字段清单。
