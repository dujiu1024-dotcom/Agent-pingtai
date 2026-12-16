# B2-03 排期 Schema 审核与定稿（签字版 v1.0）

> 状态：**架构审核结论 + 定稿契约（2026-12-16）**，只定 schema 与接口口径，不含实现代码
> 基线：`14be4ccf77e2f29237e936eb09a78ae039594211`
> 审核对象：D-05 排期契约（[D-04-D-05-D-07-contracts.md 的 D-05 节](D-04-D-05-D-07-contracts.md#d-05-排期契约)）
> 审核结论：**已拍板通过——接受新增 `scheduled_at` / `due_at`，不复用 `available_at`（2026-12-16）**
> 索引：[B2 契约与冻结清单索引](../plan/B2-CONTRACT-INDEX.md)
> 关联：[B2-01 落地页契约](../frontend/B2-01-landing-page-contract.md)、[task-command-center.md](../frontend/task-command-center.md)

## 0. 结论先行

D-05 的业务目标（只解决“什么时候开始”“什么时候到期”）成立，可以直接照此实现。D-05.3 原写“把计划开始映射到已有的 `available_at`”，会破坏队列语义；该写法已被否决，**已拍板改为新增 `scheduled_at` / `due_at` 两列**。

| 审核项 | 结论 | 依据 |
|---|---|---|
| 计划日字段 | **已拍板：新增 `scheduled_at`，`available_at` 不兼任“计划开始”** | `available_at` 被重试退避重写：`agent_platform/control_plane/tasks.py:313-325`（`fail()` 在 `:320` 写 `available_at=now()+delay`）；若用户排到明天 9 点，一次失败就会被改成“现在 + 2^n 秒” |
| 截止日字段 | **通过（需补 schema）**：新增 `due_at`，当前不存在 | `028_task_center_interventions.sql:3-30` 无 `due_at`；全仓库无其它迁移补此列 |
| 默认规则 | **有条件通过**：必须区分“未指定”与“指定为现在” | 若缺省写 `now()`，无法回显用户真实意图，也无法做“未排期”统计 |
| 租户隔离 | **通过（需补索引与查询约束）** | 主键 `(tenant_id, task_id)` 已隔离（`028:26`）；新增索引必须 `tenant_id` 前缀，现有队列索引缺租户前缀（`028:35-36`） |
| 空值语义 | **有条件通过**：NULL 只表示“未排期 / 无截止”，禁止用 0 / epoch / now() 兜底 | D-05.3 未定义空值，前端文档已明确“无可信 due_at 时禁用 Gantt”（`docs/frontend/task-command-center.md:6,18`） |
| 定时作业边界 | **通过** | `099_scheduled_jobs.sql` 只支持 `interval_seconds`，与个人日程无交集；不得互写 |

## 1. 现有事实（证据）

| 事实 | 位置 |
|---|---|
| 任务表有 `available_at timestamptz NOT NULL DEFAULT now()` | `agent_platform/storage/postgres/028_task_center_interventions.sql:20` |
| 任务表**没有** `due_at`、`scheduled_at`、计划开始字段 | 同上 `:3-30`；`grep due_at` 仅命中告警表 `076_alert_operations_reliability.sql:8` |
| worker 领取条件：`status='queued' AND available_at<=now()`，排序 `priority DESC, available_at, created_at` | `control_plane/tasks.py:238-245` |
| 失败重试把 `available_at` 改写为 `now()+退避秒数` | `control_plane/tasks.py:313-325` |
| `submit_task` 不接受任何时间参数，只接受 `priority/idempotency_key` 等 | `control_plane/tasks.py:42-107`；HTTP 层同样只透传 `priority`（`agent_platform/api/workbench.py:128-168`） |
| 任务 HTTP 只有 `GET/POST /tasks`、`GET /tasks/{id}`、`retry`、`cancel`，**没有** 排期 PATCH | `api/workbench.py:114-235`、`297` |
| 队列索引 `(status, priority DESC, available_at, ...)` 无 `tenant_id` 前缀 | `028:35-36`（多租户下按租户领取会退化为全表扫描） |
| 前端任务中心明确：拿到可信 `due_at` 前禁用 Gantt，不推算 | `docs/frontend/task-command-center.md:6,18` |

## 2. 定稿 Schema

### 2.1 字段

| 字段 | 类型 | 可空 | 语义 | 写入方 |
|---|---|---|---|---|
| `available_at` | timestamptz NOT NULL DEFAULT now() | 否 | **队列可领取时间**，只表达“现在能不能被 worker 领”，由系统写 | 系统（创建、重试退避、准入） |
| `scheduled_at` | timestamptz NULL（新增） | 是 | **计划开始**，用户意图，系统不改写 | 用户 / 派活方（创建、PATCH） |
| `due_at` | timestamptz NULL（新增） | 是 | **计划截止**，用户意图 | 用户 / 派活方（创建、PATCH） |
| `finished_at` | timestamptz NULL（已有） | 是 | 实际结束 | 系统 |

铁律：

1. `available_at` 与 `scheduled_at` **语义分离**，任何代码不得用其中一个冒充另一个。
2. 重试退避只写 `available_at`；`scheduled_at` 一经写入不因失败、重启、改派而变。
3. 领取条件改为：`status='queued' AND available_at<=now() AND (scheduled_at IS NULL OR scheduled_at<=now())`。
4. 排序改为：`ORDER BY priority DESC, COALESCE(scheduled_at, available_at), created_at`。
5. 逾期判定：`due_at IS NOT NULL AND due_at < now() AND status NOT IN ('succeeded','failed','cancelled')`。

### 2.2 迁移 115 规格（描述，不是实现）

文件：`agent_platform/storage/postgres/115_task_schedule.sql` + `.sha256`，`BEGIN/COMMIT`，全部幂等：

```sql
-- 契约描述
ALTER TABLE platform_tasks ADD COLUMN IF NOT EXISTS scheduled_at timestamptz;
ALTER TABLE platform_tasks ADD COLUMN IF NOT EXISTS due_at timestamptz;

-- 截止必须晚于计划开始（两者都有时）
-- ALTER TABLE ... ADD CONSTRAINT ck_task_due_after_scheduled
--   CHECK (due_at IS NULL OR scheduled_at IS NULL OR due_at > scheduled_at);

CREATE INDEX IF NOT EXISTS idx_platform_tasks_schedule
    ON platform_tasks (tenant_id, scheduled_at)
    WHERE scheduled_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_platform_tasks_due
    ON platform_tasks (tenant_id, status, due_at)
    WHERE due_at IS NOT NULL;
```

约束取舍：

- `CHECK` 必须允许“只有 `due_at`、没有 `scheduled_at`”，否则无法表达“这活今天内做完，什么时候开始你定”。
- 不新增触发器、不新增表；排期不是日程实体，不引入 `platform_schedule_events`。
- `028` 的队列索引不复用；`idx_platform_tasks_queue` 是否加 `tenant_id` 前缀是独立性能项，不在 115 内含改（避免同时改队列行为），列入 B2-03 后续。

### 2.3 默认规则

| 场景 | 规则 | 说明 |
|---|---|---|
| 创建时不传 `scheduled_at` | 落 `NULL`，等于“尽快” | 不写 `now()`：写 `now()` 会丢失“未排期”语义，也无法统计 |
| 创建时不传 `due_at` | 落 `NULL`，等于“无截止” | 不参与逾期统计，不推算 |
| 只传 `due_at` | 允许 | `scheduled_at` 保持 NULL |
| 两者都传且 `due_at <= scheduled_at` | **422** | 错误码 `invalid_schedule_range` |
| `scheduled_at` 早于当前时间 | 允许落库，响应回显 `scheduled_in_past: true` | 支持补录与迁移；worker 立即满足领取条件，无需特殊分支 |
| 任务已终态（`succeeded/failed/cancelled`） | 禁止改排期，409 `task_terminal` | 历史不可改写 |
| 任务 `running/cancelling` | 允许改 `due_at`，禁止改 `scheduled_at` | 已经开始，计划开始无意义 |
| 时间格式 | 必须 ISO-8601 **带偏移**；无偏移 422 | 禁止按服务器时区猜测，避免跨时区静默偏移 |
| 存储时区 | `timestamptz`（UTC 存储），展示按 `Asia/Shanghai` | 与全平台一致 |

### 2.4 空值语义

| 值 | 含义 | 不得解释为 |
|---|---|---|
| `scheduled_at IS NULL` | 未指定计划开始（尽快） | 0、epoch、创建时间、`available_at` |
| `due_at IS NULL` | 无截止 | 无期限即“今天”、`scheduled_at + 1 天`、`now()` |
| `finished_at IS NULL` | 未结束 | 未开始（用 `status` 判断） |
| API 缺字段 vs 显式 `null` | PATCH 中缺字段 = 不改；显式 `null` = 清空排期 | 二者不可合并 |

### 2.5 租户隔离

- 主键 `(tenant_id, task_id)` 已隔离；新增索引一律 `tenant_id` 前缀（见 2.2）。
- 所有读写路径强制 `tenant_id` 来自认证主体；跨租户 `task_id` 返回 404，不泄露存在性（沿用 `workbench.py:100-112` 的 `task_context`）。
- 排期 PATCH 权限：仅任务创建人（`actor_id`）或有管理权限者；`agent` 身份不得改他人任务排期。
- 派活（D-04）场景：子任务继承父任务 `scheduled_at` 为空，不得自动复制父排期；`due_at` 若父任务有截止，子任务默认继承，可覆盖。

## 3. 接口契约

### 3.1 创建时携带排期

`POST /api/platform/v1/workbench/tasks` 增加可选字段：

```json
{ "agent_id": "finance", "input": { "prompt": "整理本周账单" },
  "scheduled_at": "2026-12-16T09:00:00+08:00",
  "due_at": "2026-12-16T18:00:00+08:00" }
```

- 响应必须回显两个字段与 `scheduled_in_past`；缺省回 `null`，不得省略键。
- 幂等重放（同 `idempotency_key`）返回原任务，**不重新计算排期**。

### 3.2 只改排期

`PATCH /api/platform/v1/workbench/tasks/{task_id}/schedule`

```json
{ "scheduled_at": "2026-12-17T09:00:00+08:00", "due_at": null }
```

- 缺字段不改、显式 `null` 清空；改后必须审计（`task.schedule.update`，含 before/after 与 actor）。
- 不改 `input` / `output` / `status` / `priority`；不触发重新排队。
- 若原任务已 `queued` 且新 `scheduled_at` 在未来，**只影响领取条件**，不改 `available_at`。

### 3.3 日程视图

`GET /api/platform/v1/workbench/schedule?from=&to=&agent_id=&status=`

- `from` / `to` 必填，最大跨度 90 天，闭区间；按 `scheduled_at` 落格。
- 返回 `items[]`：`task_id/title/agent_id/status/scheduled_at/due_at/is_overdue`。
- `scheduled_at IS NULL` 的任务**不进入 items**（避免伪造时间轴），改为返回 `unscheduled_count`；前端据此显示“未排期 N 条”。
- `is_overdue` 只做标记，不自动改期、不改状态、不发通知（提醒另属通知域）。

## 4. 与 B2-01 的承载

- 主导航“日程” → `/workspace/tasks?view=schedule`，主责 #745；`/admin/scheduler/jobs` 仍是系统定时作业页，不作为个人日程。
- B2-03 未落地前，`view=schedule` 显示“日程能力未上线”空态，不展示假数据；入口 path 必须可达。

## 5. 风险与影响面

| 风险 | 影响 | 缓解 |
|---|---|---|
| 改 `claim_next` 的 WHERE 与 ORDER BY | 领取行为变化，可能影响吞吐与公平性 | 先用 `EXPLAIN` 验证索引命中；灰度期保留开关；并发领取测试（SKIP LOCKED 不变） |
| 新增两个索引 | 写入放大 | `WHERE ... IS NOT NULL` 部分索引，空值不建条目 |
| 时钟与时区 | 逾期误判 | 全部 `timestamptz`；API 强制带偏移；逾期比较用数据库 `now()`，不用应用时钟 |
| PATCH 权限过宽 | 越权改他人排期 | 复用 `task_context` 鉴权 + 创建人校验；审计必留 |
| 与 D-04 派活耦合 | 子任务排期继承混乱 | 契约固定：`scheduled_at` 不继承、`due_at` 默认继承 |

## 6. 验收标准

1. 115 在空库与已跑 028 的库上幂等执行，带 `.sha256`，不新增重复编号；`validate_migrations.py` 保持绿。
2. 排期不丢：任务失败重试 3 次后，`scheduled_at` 与 `due_at` 均不变（对比 `available_at` 已被改写）。
3. 领取正确：`scheduled_at` 未来的任务不被领取；到点后被领取且只被领取一次（并发 10 worker）。
4. 校验正确：`due_at <= scheduled_at` 返回 422；无偏移时间返回 422；终态任务改排期返回 409。
5. 空值正确：不传 `scheduled_at` 时该列为 NULL 且不影响领取；缺 `due_at` 的任务不出现在逾期统计中。
6. 租户隔离：跨租户 `task_id` 的 GET / PATCH 均 404；`GET /schedule` 只返回本租户数据。
7. 审计：每次 PATCH 产生一条 `task.schedule.update`，含 before/after。
8. 视图：`GET /schedule` 在 `from/to` 内按 `scheduled_at` 归格；超过 90 天返回 422；未排期只出计数。

## 7. 签字

**结论：已拍板通过。** 条件：

1. 采纳 2.1 第 1～5 条铁律，D-05.3“`available_at` 即计划开始”不再有效。
2. 115 迁移与本契约字段/索引/CHECK 一致；不增表、不增触发器。
3. 默认规则与空值语义按 2.3 / 2.4 执行，缺省值不写 `now()`。
4. `claim_next` 的 WHERE/ORDER BY 变更必须带并发领取测试，才允许进入 B2-03 实现。

架构签字：架构师（2026-12-16）

## 8. 已拍板与剩余默认

已拍板（2026-12-16，不再讨论）：

- **接受新增 `scheduled_at` / `due_at`，不复用 `available_at`**；`available_at` 只保留“队列可领取”语义。

以下按本契约既有默认执行，不新增决策：

| 项 | 当前默认 |
|---|---|
| 计划与截止 | 两者都要，缺省都为空；不推算、不互相填充 |
| 重复任务 | 只支持一次性排期，不做每天/每周 |
| 逾期处理 | 只标记 `is_overdue`，不自动提醒、不自动改期 |
| 容量模型 | 不做按 Agent 容量排期 |
| 未排期任务 | 日程视图只返回计数 `unscheduled_count`，不伪造时间格 |
5. 未排期任务是否要在日程视图里单独成列（当前只给计数）。
