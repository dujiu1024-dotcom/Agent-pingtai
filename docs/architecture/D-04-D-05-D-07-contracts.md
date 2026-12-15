# D-04 / D-05 / D-07 技术侧定稿草案

> 状态：C6 技术侧定稿草案（只写需求与契约，不写实现）
> 日期：2026-12-15
> 标注：每个条目末尾列“仍需用户拍板”；未拍板前不得进入实现。
> 关联：[B2-01 落地页契约](../frontend/B2-01-landing-page-contract.md)、[B2-05 财务账本契约](B2-05-finance-ledger-contract.md)、[B1-04 审批闭环](B1-04-approval-closed-loop-signoff.md)

## D-04 派活契约

### D-04.1 目标

“一句话把活安排下去”分成两种派活：

1. **人 → Agent**：用户提交任务，指定 Agent，进入任务队列。
2. **Agent → Agent**：执行中的 Agent 通过 `task_dispatch` 把子活转派给另一个已发布 Agent。

本轮只定契约，不做自动排期/自动拆活的智能决策。

### D-04.2 现有事实

| 事实 | 位置 |
|---|---|
| 任务提交接口已存在，支持 `agent_id/input/project_id/session_id/priority/idempotency_key` | `agent_platform/control_plane/tasks.py:42-107` |
| 任务表已有 `parent` 语义缺失：只有 `run_id`，没有 `parent_task_id` | `028_task_center_interventions.sql:3-30` |
| `task_dispatch` 工具会创建子任务 + 子 Run，并等待/回写 | `agent_platform/tools/registry_tools.py:214-409` |
| `task_dispatch` 禁止派给自己 | `registry_tools.py:240-253` |
| 子 Run 的 `parent_run_id` 在 INSERT 时被写成 `NULL`，只把 `parent_run_id` 放进任务输入 JSON | `registry_tools.py:373-381`、`386-400` |
| 派活会消耗预算，但当前没有深度/子任务数限制 | `registry_tools.py:233-238` |

### D-04.3 契约

**人 → Agent**

`POST /api/platform/v1/workbench/tasks`

```json
{
  "agent_id": "ops",
  "input": { "prompt": "把本周账单整理成表" },
  "project_id": "proj-1",
  "session_id": null,
  "priority": 100,
  "idempotency_key": "user-1-2026-12-15-001"
}
```

- `agent_id` 必须是当前租户 active 的已发布 Agent；否则 403/409，不创建任务。
- `idempotency_key` 唯一索引 `(tenant_id, actor_id, idempotency_key)` 已存在；重复提交返回原任务，不重复扣预算。
- 一个任务只对应一个执行 Agent；不因“没找到人”自动改派。
- 任务进入 `queued`，worker 领取后 `running`；终态 `succeeded/failed/cancelled`。

**Agent → Agent**

`task_dispatch` 工具参数：

```json
{
  "agent_id": "finance",
  "prompt": "核对 12 月报销单",
  "wait_seconds": 60
}
```

契约要求：

1. 目标必须是已发布 Agent；不存在返回错误，不自动创建。
2. 禁止 self-dispatch（保留现有守卫）。
3. 子任务必须写入 `parent_task_id` 与 `parent_run_id`；当前 `parent_run_id` 被写 NULL，属于契约违背，B1/D-04 实现必须修正。
4. 子任务与父任务共享 `budget_root_run_id` 与预算血缘；子任务预算不得超过父任务剩余预算。
5. 默认最大深度 3、单父任务最大子任务数 20；超限返回 `dispatch_limit_exceeded`，不创建任务。
6. 默认 `wait_seconds` 上限 300；超时返回 `run_id` 与 `status=running`，由父 Agent 决定是否继续等待。
7. 同一 `(tenant_id, parent_run_id, target_agent_id, prompt_hash)` 在短时间内重复调用应幂等，返回已有子任务/子 Run，避免模型重试导致重复派活。
8. 子任务结果回写父会话必须可审计；回写失败不得影响子任务终态。

**任务关联查询**

`GET /api/platform/v1/workbench/tasks/{task_id}/children` 返回子任务列表：

```json
{
  "items": [
    { "task_id": "uuid", "agent_id": "finance", "status": "running", "run_id": "uuid", "parent_task_id": "uuid" }
  ]
}
```

### D-04.4 状态与错误码

| 场景 | HTTP/工具结果 | 说明 |
|---|---|---|
| Agent 不存在/未发布 | 409 `agent_not_available` | 不创建任务 |
| 非本租户 | 404 | 不泄露存在性 |
| 幂等冲突（同 key 不同输入） | 409 `idempotency_conflict` | 已有任务保持不变 |
| 自派 | 工具返回 `rejected/self_dispatch` | 不抛异常，便于模型改派 |
| 超深度/超子任务数 | 409 `dispatch_limit_exceeded` | 需用户确认后人工拆 |
| 目标 Agent 无权限/配额不足 | 403/429 | 不创建子 Run |

### D-04.5 仍需用户拍板

- Agent 之间派活是否需要用户逐次点头（当前默认 L1 自动放行），还是仅“钱/装上/身份”类需要审批。
- 最大深度 3、子任务数 20 是否合适；是否允许按租户配置。
- 派活失败时，父 Agent 是否应自动改派给下一个 Agent（本轮默认不自动改派）。
- 子任务结果是否必须回写父会话，还是只落任务中心。

## D-05 排期契约

### D-05.1 目标

“日程”只解决两件事：

1. 任务**什么时候开始**（不早于某时间执行）。
2. 任务**什么时候到期**（用于临期/逾期提醒）。

不做日历拖拽、不做自动排班算法、不做资源容量规划。

### D-05.2 现有事实

| 事实 | 位置 |
|---|---|
| 任务表有 `available_at`，worker 只在 `available_at<=now()` 时领取 | `028_task_center_interventions.sql:20`、`control_plane/tasks.py:230-250` |
| 任务表没有 `due_at`、没有计划开始时间字段 | `028_task_center_interventions.sql:3-30` |
| 平台定时作业表只支持固定间隔 `interval_seconds`，无 cron、无一次性定时 | `099_scheduled_jobs.sql:5-28` |
| 前端任务文档明确：没有可信 `due_at` 前禁用 Gantt | `docs/frontend/task-command-center.md` |

### D-05.3 契约

**字段**

- `available_at`：任务最早可执行时间（已有）。语义定为“计划开始”。
- `due_at`：新增可空 timestamptz，语义为“计划截止”。
- 所有时间存 UTC，展示按 `Asia/Shanghai`；API 输入输出 ISO-8601 带时区。

**接口**

`POST /api/platform/v1/workbench/tasks` 增加可选字段：

```json
{
  "scheduled_at": "2026-12-16T09:00:00+08:00",
  "due_at": "2026-12-16T18:00:00+08:00"
}
```

- `scheduled_at` 映射到 `available_at`；不早于当前时间由前端提示，后端不做强制回填。
- `due_at` 必须晚于 `scheduled_at`（若两者都有）；否则 422。
- 只更新排期：

`PATCH /api/platform/v1/workbench/tasks/{task_id}/schedule`

```json
{ "scheduled_at": "...", "due_at": "..." }
```

- 仅任务创建人或有管理权限者可改；已终态任务不可改排期。
- 改排期必须审计，且不改变任务输入/输出。

**日程视图**

`GET /api/platform/v1/workbench/schedule?from=&to=&agent_id=&status=`

返回：

```json
{
  "items": [
    {
      "task_id": "uuid",
      "title": "整理本周账单",
      "agent_id": "finance",
      "status": "queued",
      "scheduled_at": "2026-12-16T09:00:00+08:00",
      "due_at": "2026-12-16T18:00:00+08:00",
      "is_overdue": false
    }
  ]
}
```

- `from/to` 必填，最大跨度 90 天；按 `scheduled_at` 落格。
- 逾期判定：`due_at < now()` 且任务未终态。
- 无 `due_at` 的任务仍显示，但不参与逾期统计；不推算。

**定时作业边界**

- `platform_scheduled_jobs` 继续只服务系统巡检/逾期扫描等周期作业，不是个人日程。
- 本轮不引入 cron 表达式；需要 cron 时单独评审。
- 任务排期与定时作业不得互相写入。

### D-05.4 与 B2-01 的承载关系

- 主导航“日程”指向 `/workspace/tasks?view=schedule`，主责 #745。
- `/admin/scheduler/jobs` 仍是系统定时作业页，主责 #751，不作为个人日程入口。
- D-05 未交付前，`view=schedule` 显示“日程能力未上线”空态，不展示假数据。

### D-05.5 仍需用户拍板

- “日程”是计划开始时间还是截止时间优先？还是两者都要。
- 是否需要重复任务（每天/每周）；本轮默认只支持一次性排期。
- 逾期后是否自动重排/提醒；默认只标记逾期，不自动改期。
- 是否需要按 Agent 容量排期；默认不做容量模型。

## D-07 财务范围契约

### D-07.1 目标

明确“账”这一本账的边界：只记公司真实资金流水，不做支付、不做复式会计、不与模型成本混账。

### D-07.2 范围内

- 租户级单式账本：一个租户可有多个账本（默认 `main`）。
- 收入/支出流水，金额正数，方向由类型决定。
- 凭证文件关联（发票/收据/截图）。
- 流水查询、分类汇总、余额、冲正。
- Agent 通过 L2 工具记账（走 B1-04 审批）。
- 人工通过 B2-05 API 记账（走 `finance.write` 权限）。
- 导出 CSV（只读，按当前筛选）。

### D-07.3 范围外（本轮永久或暂不开放）

| 项 | 结论 | 理由 |
|---|---|---|
| 支付、转账、退款、代扣 | **永久不开放** | 钱的动作红线；平台只记账，不碰资金通道 |
| 银行/支付网关直连 | 永久不开放 | 同上，且属外部基础设施 |
| 发票开具、税务申报 | 暂不做 | 需合规资质与外部系统 |
| 工资/社保计算 | 暂不做 | 属 HR 系统 |
| 复式记账、总账/明细账、资产负债表 | 暂不做 | 两表契约只支持单式流水 |
| 多币种与汇率 | 暂不做 | 需汇率表与折算规则 |
| 预算编制/审批流 | 暂不做 | 与配额/审批域不同，需单独设计 |
| 与模型成本自动对账 | 不做隐式合并 | 成本是估算账本，财务是真实资金；只能显式入账 |

### D-07.4 权限与审计

- `finance.read`：查看账本/流水/汇总。
- `finance.write`：建账、记账、冲正。
- 是否增加 `finance.approve` 由用户拍板；若增加，大额支出需双人复核。
- 所有写操作审计；审计字段与 B2-05 第 4 节一致。
- Agent 记账必须 L2 审批；人工记账必须 `finance.write`；两条入口共享同一服务层。

### D-07.5 数据保留

- 流水 append-only；不提供删除 API。
- 冲正不删除原流水；保留 `reverses_entry_id`。
- 账本删除：默认禁止；如需归档，使用 `archived_at` 字段并保留数据（本轮不实现）。
- 导出不包含其他租户数据；导出动作审计。

### D-07.6 仍需用户拍板

- 是否只做 CNY；多币种是否在可见未来需要。
- 支出凭证是否强制；收入是否也要凭证。
- 是否需要大额支出双人复核；阈值多少。
- 是否需要把模型成本按项目/Agent 归集进财务账（显式入账），还是两本账永久分开。
- 冲正是否限制时间窗口；是否需要作废标记而非冲正。

## 统一验收口径

1. D-04：人→Agent、Agent→Agent 两条链路均可追踪到父任务/父 Run；重复派活不重复扣预算；超限失败可解释。
2. D-05：任务可按计划开始时间排队，按截止时间标记逾期；日程视图不伪造数据。
3. D-07：财务两表只记真实资金流水；支付/转账/退款无任何工具或 API 入口。
4. 三条契约涉及的接口变更必须先更新 `docs/frontend/page-map.md` 与 `route-contract.md`，再接前端。
5. 未拍板项不得由实现方自行决定；需在 PR 描述中引用用户确认。
