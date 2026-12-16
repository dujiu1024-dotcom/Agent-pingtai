# B2-03 排期 Schema 审核与定稿（签字版 v1.1）

> 状态：**架构签字版 v1.1（2026-12-16）**，只定 schema 与接口口径，不含实现代码
> 基线：`14be4ccf77e2f29237e936eb09a78ae039594211`
> 审核对象：D-05 排期契约（[D-04-D-05-D-07-contracts.md 的 D-05 节](D-04-D-05-D-07-contracts.md#d-05-排期契约)）
> 签字结论：**已拍板通过；v1.0 的“加在 `platform_tasks`”判断有误，v1.1 改为 `platform_runs` 单表**
> 索引：[B2 契约与冻结清单索引](../plan/B2-CONTRACT-INDEX.md)
> 关联：[B2-01 落地页契约](../frontend/B2-01-landing-page-contract.md)、[task-command-center.md](../frontend/task-command-center.md)、[B2-02 规则路由](B2-02-routing-boundary.md)

## 0. 勘误：排期列到底加在哪张表

后端反馈成立。v1.0 沿用了 D-05 的“任务表有 `available_at`”这一前提，但那条前提描述的是**测试与派活工具走的那条路径**，不是生产控制台的任务路径。

### 0.1 四个问题的定稿答案

| 问题 | 定稿答案 |
|---|---|
| 1) 排期列加在哪张表 | **只加 `platform_runs`**。`platform_tasks` 不加列、不做双写映射。 |
| 2) 迁移 115 是否调整 | **需要重写**：目标表从 `platform_tasks` 改为 `platform_runs`；索引同步；不再出现 `ALTER TABLE platform_tasks`。 |
| 3) 前端「今天/逾期」查哪张表、按什么字段 | 查 `platform_runs`；今天按 `scheduled_at` 或 `due_at` 落在本地日（`Asia/Shanghai`）且未终态，逾期按 `due_at < now()` 且未终态。前端只调 `GET /workbench/tasks?due=today|overdue`，不直连库。 |
| 4) `available_at` 与 `scheduled_at` 的职责边界 | `available_at` 只存在于 `platform_tasks`（派活/测试用的旧队列），**生产任务路径不读它、也不新增它**；`scheduled_at` 是 `platform_runs` 上的用户意图，只影响“能不能被领取”，不被任何重试/退避改写。 |

### 0.2 证据

| 事实 | 位置 |
|---|---|
| 生产 `POST /workbench/tasks` 由 `RegistryBackedTaskCenterService` 承接 | `agent_platform/runtime/production_composition.py:75-80`（`create_registry_backed_task_service_resolver`）；`api/app.py:592` 注入 |
| 该服务写的是 `platform_runs`（含 `task_id`、`dispatch_ready`） | `agent_platform/runtime/postgres_lifecycle.py:168` 的 INSERT 列清单；`runtime/workbench_tasks.py:382-470` 的 `submit_task` |
| 任务列表也读 `platform_runs` | `runtime/workbench_tasks.py:371-380` → `postgres_lifecycle.py:209-210`：`FROM platform_runs WHERE tenant_id=%s AND created_by=%s ORDER BY created_at DESC` |
| 生产 worker 领取条件在 `platform_runs` 上 | `postgres_lifecycle.py:396-413`：`WHERE task_id IS NOT NULL AND dispatch_ready=true ... ORDER BY priority DESC,created_at FOR UPDATE SKIP LOCKED` |
| `platform_runs` **没有** `available_at` | 全量迁移检索 `platform_runs ADD COLUMN ... available` 结果为 0；`available_at` 只出现在 `platform_tasks`（`028_task_center_interventions.sql:20`）等队列表 |
| `platform_tasks` 的生产消费者只有派活工具 | `PostgresTaskCenterService`（`control_plane/tasks.py:31`）仅被 `tests/test_task_center_interventions_postgres_integration.py` 引用；`task_dispatch` 工具直插 `platform_tasks`（`tools/registry_tools.py:377`）；`production.py` / `deploy/local_app.py` / `worker.py` 均不启动 `TaskQueueWorker` |
| 生产重试是“新建一条 run”，没有退避列 | `workbench_tasks.py:555-608` 的 `retry_task` → `postgres_lifecycle.py:85` `create_retry_task_run`；无 `available_at`/延后字段 |
| 两表当前都没有 `scheduled_at` / `due_at` | `028_task_center_interventions.sql:3-30`；`001_platform_core.sql:40-64` 及后续 ALTER |

### 0.3 为什么不做“两处映射”

`platform_tasks` 在生产链路上没有读取方（不领取、不列表），如果两处都加列再同步，会得到两套时钟、两处重试语义和一份永远对不上的数据；`task_dispatch` 只是把子任务落成一条 `platform_tasks` 记录 + 一条子 run，用户可见、可排期的实体仍是 run。因此**单一事实源选 `platform_runs`**，`platform_tasks` 保持原样（若将来把 `PostgresTaskCenterService` 重新上线，再单独迁移，不在本轮）。

## 1. 现状事实（生产任务路径）

| 事实 | 位置 |
|---|---|
| `platform_runs` 有 `task_id text`、`dispatch_ready`、`priority`、`retry_of_run_id`、`created_by` | `001_platform_core.sql:40-64`；`025_workbench_task_execution.sql`、`044_workbench_task_priority.sql`、`046_workbench_task_retry.sql` |
| 任务视图对外字段含 `task_id`/`run_id`/`status`/`priority`/`created_at`/`finished_at`，**没有** 任何计划时间字段 | `runtime/workbench_tasks.py:93-127` 的 `_task_view` |
| 列表接口无任何时间过滤 | `runtime/workbench_tasks.py:371-380`；`postgres_lifecycle.py:209-210` |
| 任务 HTTP 只有 `GET/POST /tasks`、`GET /tasks/{id}`、`retry`、`cancel`，**没有** 排期 PATCH | `api/workbench.py:114-235`、`:297` |
| 前端任务中心明确：拿到可信 `due_at` 前禁用 Gantt，不推算 | `docs/frontend/task-command-center.md:6,18` |
| 队列索引不支持按排期过滤 | `postgres_lifecycle.py:396-413` 现用 `ORDER BY priority DESC,created_at` |

## 2. 定稿 Schema

### 2.1 表定位与铁律

1. 排期列只加在 **`platform_runs`**；`platform_tasks` 不新增列、不同步、不做视图映射。
2. `platform_runs` **不新增** `available_at`；生产路径不引入“可领取时间”这一概念，只有 `scheduled_at`。
3. 领取条件（改 `postgres_lifecycle.py:396-413`）：在原有 `task_id IS NOT NULL AND dispatch_ready=true` 之上追加 `AND (scheduled_at IS NULL OR scheduled_at <= now())`。
4. 领取排序改为：`ORDER BY priority DESC, COALESCE(scheduled_at, created_at), run_id`（避免同一时刻并列时顺序不稳定）。
5. `scheduled_at` 一经写入不因失败、重试、重启、改派而变；重试新建的 run 必须继承原 run 的 `scheduled_at` 与 `due_at`。
6. 逾期判定：`due_at IS NOT NULL AND due_at < now() AND status NOT IN ('succeeded','failed','cancelled')`。
7. 排期只影响领取与展示，不改 `input`/`output`/`priority`/`dispatch_ready`，不触发快照重建。

### 2.2 字段

| 字段 | 表 | 类型 | 可空 | 语义 | 写入方 |
|---|---|---|---|---|---|
| `scheduled_at` | `platform_runs` | timestamptz | 是 | 计划开始；NULL = 尽快 | 用户/派活方（创建、PATCH、重试继承） |
| `due_at` | `platform_runs` | timestamptz | 是 | 计划截止；NULL = 无截止 | 用户/派活方（创建、PATCH、重试继承） |
| `available_at` | `platform_tasks`（既有，**不动**） | timestamptz NOT NULL | 否 | 旧队列可领取时间，仅派活工具/测试路径使用 | 该路径内部写（含退避） |
| `created_at` | `platform_runs` | timestamptz NOT NULL | 否 | 创建时间，不等于计划开始 | 系统 |
| `finished_at` | `platform_runs` | timestamptz | 是 | 实际结束 | 系统 |

### 2.3 迁移 115 规格（重写后，描述不是实现）

文件：`agent_platform/storage/postgres/115_run_schedule.sql` + `.sha256`，`BEGIN/COMMIT`，全部幂等：

```sql
-- 契约描述：加在 platform_runs，不是 platform_tasks
ALTER TABLE platform_runs ADD COLUMN IF NOT EXISTS scheduled_at timestamptz;
ALTER TABLE platform_runs ADD COLUMN IF NOT EXISTS due_at timestamptz;

-- 契约描述：截止必须晚于计划开始（两者都有时；只给 due_at 合法）
-- ALTER TABLE platform_runs ADD CONSTRAINT ck_run_due_after_scheduled
--   CHECK (due_at IS NULL OR scheduled_at IS NULL OR due_at > scheduled_at);

CREATE INDEX IF NOT EXISTS idx_platform_runs_schedule
    ON platform_runs (tenant_id, scheduled_at)
    WHERE scheduled_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_platform_runs_due
    ON platform_runs (tenant_id, status, due_at)
    WHERE due_at IS NOT NULL;
```

调整点（相对 v1.0）：

- 目标表 `platform_tasks` → `platform_runs`；文件名 `115_task_schedule.sql` → `115_run_schedule.sql`（名字与新目标一致）。
- 不新增 `platform_tasks` 的任何 DDL；迁移全文不得对 `platform_tasks` 做任何 ALTER。
- 索引列不变（`tenant_id` 前缀、`IS NOT NULL` 部分索引），只是挂到 `platform_runs`。
- 不新增触发器、不新增排期实体表。

### 2.4 默认规则

| 场景 | 规则 | 说明 |
|---|---|---|
| 创建时不传 `scheduled_at` | 落 `NULL`，等于“尽快” | 不写 `now()`：写 `now()` 会丢失“未排期”语义，也无法统计 |
| 创建时不传 `due_at` | 落 `NULL`，等于“无截止” | 不参与逾期统计，不推算 |
| 只传 `due_at` | 允许 | `scheduled_at` 保持 NULL |
| 两者都传且 `due_at <= scheduled_at` | **422** `invalid_schedule_range` | 不写库 |
| `scheduled_at` 早于当前时间 | 允许落库，响应回显 `scheduled_in_past: true` | 支持补录；worker 立即满足领取条件 |
| 任务已终态（`succeeded/failed/cancelled`） | 禁止改排期，409 `task_terminal` | 历史不可改写 |
| 任务 `running/paused` | 允许改 `due_at`，禁止改 `scheduled_at` | 已开始，计划开始无意义 |
| 时间格式 | 必须 ISO-8601 **带偏移**；无偏移 422 | 禁止按服务器时区猜测 |
| 存储/展示 | `timestamptz`（UTC 存储），展示 `Asia/Shanghai` | 与全平台一致 |
| 手动重试 | 新 run 继承原 run 的 `scheduled_at` 与 `due_at` | 生产重试是新建 run（`create_retry_task_run`），不继承就丢排期 |
| Agent 派活（D-04） | 子 run 的 `scheduled_at` 不继承、`due_at` 默认继承父 run，可覆盖 | 与 D-04 派活契约一致 |

### 2.5 空值语义

| 值 | 含义 | 不得解释为 |
|---|---|---|
| `scheduled_at IS NULL` | 未指定计划开始（尽快） | 0、epoch、`created_at`、`available_at` |
| `due_at IS NULL` | 无截止 | 无期限即“今天”、`scheduled_at + 1 天`、`now()` |
| `finished_at IS NULL` | 未结束 | 未开始（用 `status` 判断） |
| API 缺字段 vs 显式 `null` | PATCH 中缺字段 = 不改；显式 `null` = 清空排期 | 二者不可合并 |

### 2.6 租户隔离

- 主键 `(tenant_id, run_id)` 已隔离；新增索引一律 `tenant_id` 前缀（见 2.3）。
- 所有读写强制 `tenant_id` 来自认证主体；跨租户 `run_id` / `task_id` 返回 404，不泄露存在性（沿用 `workbench.py:100-112` 的 `task_context`）。
- 排期 PATCH 权限：仅 `created_by` 本人或有管理权限者；Agent 身份不得改他人任务排期。
- 列表与日程查询必须同时带 `tenant_id` 与 `created_by`（“我的事”只到本人），管理视角需显式授权参数，不复用普通列表。

### 2.7 `available_at` 与 `scheduled_at` 的职责边界

| 维度 | `available_at`（`platform_tasks`） | `scheduled_at`（`platform_runs`） |
|---|---|---|
| 归属 | 旧任务队列 / 派活工具 / 集成测试 | 生产任务路径（控制台、飞书、API） |
| 谁写 | 该队列自身（含失败退避 `now()+2^n`） | 用户/派活方；重试时由系统继承 |
| 谁读 | `control_plane/tasks.py` 的 `claim_next` | `postgres_lifecycle.py` 的 run 领取、列表、日程视图 |
| 语义 | “现在能不能被领取”的系统调度量 | “用户希望什么时候开始”的业务意图 |
| 失败重试 | **会被改写**（`tasks.py:313-325`） | **不被改写**；重试靠继承 |
| 能否互换 | 不能 | 不能 |

结论：两者不是同一概念的两个名字；生产路径只认 `scheduled_at`，`platform_tasks` 的 `available_at` 保持原样、不迁移、不复制。

## 3. 接口契约

### 3.1 创建时携带排期

`POST /api/platform/v1/workbench/tasks` 增加可选字段：

```json
{ "agent_id": "finance", "input": { "prompt": "整理本周账单" },
  "scheduled_at": "2026-12-16T09:00:00+08:00",
  "due_at": "2026-12-16T18:00:00+08:00" }
```

- 响应必须回显 `scheduled_at` / `due_at` / `scheduled_in_past`；缺省回 `null`，不得省略键。
- 幂等重放（同 `idempotency_key`）返回原任务与原排期，**不重新计算**。
- 写入位置必须是 `platform_runs`，不是 `platform_tasks`。

### 3.2 只改排期

`PATCH /api/platform/v1/workbench/tasks/{task_id}/schedule`

```json
{ "scheduled_at": "2026-12-17T09:00:00+08:00", "due_at": null }
```

- 缺字段不改、显式 `null` 清空；改后必须审计（`task.schedule.update`，含 before/after 与 actor）。
- 不改 `input` / `output` / `status` / `priority` / `dispatch_ready`，不触发重新排队。
- `task_id` 解析到 run：使用 `platform_runs.task_id`（对外 `task_id` 与 `run_id` 同时返回）。

### 3.3 「今天 / 逾期」列表（新增，前端直接依赖）

`GET /api/platform/v1/workbench/tasks?due=today|overdue&status=&limit=`

- 一律读 `platform_runs`，不读 `platform_tasks`；`tenant_id` + `created_by` 强制。
- `due=today`：`status NOT IN ('succeeded','failed','cancelled')` 且满足任一：
  - `(scheduled_at AT TIME ZONE 'Asia/Shanghai')::date = (now() AT TIME ZONE 'Asia/Shanghai')::date`
  - `(due_at AT TIME ZONE 'Asia/Shanghai')::date = (now() AT TIME ZONE 'Asia/Shanghai')::date`
- `due=overdue`：`due_at IS NOT NULL AND due_at < now() AND status NOT IN ('succeeded','failed','cancelled')`。
- 响应 `items[]` 在 `_task_view` 基础上增加 `scheduled_at`、`due_at`、`is_overdue`、`matched_by ∈ {scheduled, due, both}`（`matched_by` 仅 `due=today` 时出现）。
- 未排期任务的计数通过 `unscheduled_count` 返回（同一 `GET /workbench/tasks` 的汇总字段或日程视图），不计入“今天”。
- 排序：`due=today` 按 `COALESCE(scheduled_at, due_at, created_at)` 升序；`due=overdue` 按 `due_at` 升序（最久逾期在前）。

### 3.4 日程视图

`GET /api/platform/v1/workbench/schedule?from=&to=&agent_id=&status=`

- `from` / `to` 必填，最大跨度 90 天，闭区间；按 `scheduled_at` 落格，数据源同为 `platform_runs`。
- `scheduled_at IS NULL` 的任务不进入 `items`（避免伪造时间轴），只返回 `unscheduled_count`。
- `is_overdue` 只做标记，不自动改期、不改状态、不发通知。

## 4. 与 B2-01 的承载

- 主导航“日程” → `/workspace/tasks?view=schedule`，主责 #745；`/admin/scheduler/jobs` 仍是系统定时作业页，不作为个人日程。
- B2-03 未落地前，`view=schedule` 显示“日程能力未上线”空态，不展示假数据；入口 path 必须可达。

## 5. 风险与影响面

| 风险 | 影响 | 缓解 |
|---|---|---|
| 改 run 领取 SQL（`postgres_lifecycle.py:396-413`） | 领取行为变化，可能影响吞吐与公平性 | 先用 `EXPLAIN` 验证索引命中；并发领取测试（`SKIP LOCKED` 不变）；灰度开关 |
| 重试未继承排期 | 重试后任务“提前跑”或丢截止 | `create_retry_task_run` 强制复制 `scheduled_at` / `due_at`，并加测试 |
| 双表漂移 | 有人以为 `platform_tasks` 也有排期 | 契约与迁移都写明不加 `platform_tasks`；评审时检查迁移全文无该表 |
| 新增两个索引 | 写入放大 | `WHERE ... IS NOT NULL` 部分索引，空值不建条目 |
| 时钟与时区 | 逾期误判 | 全部 `timestamptz`；API 强制带偏移；“今天”按 `Asia/Shanghai` 计算；逾期比较用数据库 `now()` |
| PATCH 权限过宽 | 越权改他人排期 | 复用 `task_context` 鉴权 + `created_by` 校验；审计必留 |

## 6. 验收标准

1. 115 在空库与已跑 028 的库上幂等执行，带 `.sha256`，不新增重复编号；`validate_migrations.py` 保持绿。
2. 迁移全文不对 `platform_tasks` 做任何 ALTER；`platform_tasks` 结构与基线一致。
3. 排期不丢：手动重试生成的新 run 与原 run 的 `scheduled_at` / `due_at` 完全一致（生产重试即新建 run）。
4. 领取正确：`scheduled_at` 在未来的 run 不被 worker 领取；到点后被领取且只被领取一次（并发 10 worker，`SKIP LOCKED`）。
5. 校验正确：`due_at <= scheduled_at` 返回 422；无偏移时间返回 422；终态任务改排期返回 409。
6. 空值正确：不传 `scheduled_at` 时该列为 NULL 且不影响领取；缺 `due_at` 的任务不出现在逾期统计中。
7. 列表正确：`GET /workbench/tasks?due=today` 只返回本地日内的未终态任务并给 `matched_by`；`due=overdue` 只返回 `due_at < now()` 的未终态任务；两者都不返回 `platform_tasks` 数据。
8. 租户隔离：跨租户 `task_id` 的 GET / PATCH 均 404；列表与日程只返回本租户、且默认只本人 `created_by`。
9. 审计：每次 PATCH 产生一条 `task.schedule.update`，含 before/after。
10. 视图：`GET /schedule` 在 `from/to` 内按 `scheduled_at` 归格；超过 90 天返回 422；未排期只出计数。

## 7. 签字

**结论：已拍板通过（含表定位勘误）。** 条件：

1. 排期列只落 `platform_runs`；`platform_tasks` 不加列、不双写。
2. 领取 SQL 与排序按 2.1 第 3～4 条修改，并带并发领取测试。
3. 重试必须继承 `scheduled_at` / `due_at`（生产重试是新建 run）。
4. 默认规则与空值语义按 2.4 / 2.5 执行，缺省值不写 `now()`。
5. 前端“今天/逾期”只经 `GET /workbench/tasks?due=…` 读取，不直连库、不自造时间。

架构签字：架构师（2026-12-16）

## 8. 已拍板与剩余默认

已拍板（2026-12-16，不再讨论）：

1. **接受新增 `scheduled_at` / `due_at`，不复用 `available_at`。**
2. **表定位：只加 `platform_runs`**（v1.1 勘误）；`platform_tasks` 保持原样。
3. **前端「今天/逾期」读 `platform_runs` 的这两个字段**，由 `GET /workbench/tasks?due=` 提供。

以下按本契约既有默认执行，不新增决策：

| 项 | 当前默认 |
|---|---|
| 计划与截止 | 两者都要，缺省都为空；不推算、不互相填充 |
| 重复任务 | 只支持一次性排期，不做每天/每周 |
| 逾期处理 | 只标记 `is_overdue`，不自动提醒、不自动改期 |
| 容量模型 | 不做按 Agent 容量排期 |
| 未排期任务 | 只返回 `unscheduled_count`，不伪造时间格 |
| `platform_tasks` | 不迁移、不补列；若未来重新启用旧任务队列，另起迁移 |
