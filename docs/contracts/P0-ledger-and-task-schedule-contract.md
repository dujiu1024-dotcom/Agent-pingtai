# P0 跨端契约初稿：账本 API 与任务「计划日 / 截止日」

> 状态：**契约初稿，待评审（2026-12-17）**。只定契约，不含实现代码。
> 基线：`071272a`
> 范围：① 账本（ledger）读模型与写入口；② 任务的 `scheduled_at`（计划日）与 `due_at`（截止日）。
> 关联：[B2-05 财务两表契约](B2-05-finance-ledger-contract.md)、[B2-03 排期 Schema 审核](B2-03-schedule-schema-review.md)、[B2 契约索引](../plan/B2-CONTRACT-INDEX.md)、[配额用量报告 API](配额用量报告API.md)

## 0. 结论先行

审查结论把「账本 API」「计划日/截止日」列为 P0，但**两项都不是从零新建**：仓库里已经有一套现金账（B2-05）和一套排期列（B2-03），且都已落库、已有 HTTP 入口。真正的缺口是：**成本账没有对外账本读模型、成本没有按任务归因、成本侧没有游标分页；排期的「今天」判定、未排期计数、变更留痕三处实现与已签契约不一致。**

| 事项 | 结论 | 需要变更条数 |
|---|---|---|
| 账本 API | 保持「现金账 / 成本账」两本物理账**不合并**；新增一个**只读统一账本读模型** `/ledger/*` 供首页「账」使用；写入口只保留现金账，成本账只由系统写入 | 7（L5–L8、L10、L12、L13）；另 1 条明确不做（L11） |
| 计划日 / `due_at` | 类型、时区、可空语义、校验主体**全部沿用现状**（`timestamptz`，非 date）；需要补齐「今天」判定口径、未排期计数口径、变更留痕、`planned_date` 派生字段 | 8（S5–S10、S12、S13；其中 S13 的 `due=none` **非 P0**，不计入本轮） |

一句话口径：**账本 = 一个只读游标流 + 两个互不写入的物理账；排期 = 两个 UTC 时刻 + 一个由服务端派生的本地自然日，任何变更留痕不可缺。**

---

## 1. 现状事实（先读代码再定契约）

### 1.1 计量与成本数据实际落在哪

成本数据**不在财务账里**，落在配额域的四张表 + 两个 Run 级预算表：

| 数据 | 物理落点 | 证据 |
|---|---|---|
| 模型调用实际用量（Token / 成本 / 工具 / 存储） | `platform_usage_ledger`（`cost_usd numeric(20,8)`，`occurred_at`/`recorded_at` 双时间） | `agent_platform/storage/postgres/016_tenant_quotas_cost.sql:42-62` |
| 预算（租户/项目/Agent/模型 × 周期） | `platform_quota_budgets` | `016_tenant_quotas_cost.sql:3-18` |
| 预占（活跃并发/额度） | `platform_quota_reservations`（同 run+scope 仅一条 `active`） | `016:19-38` |
| 账单对账快照 | `platform_usage_reconciliation`（`UNIQUE(tenant,period,source)`） | `016:69-80` |
| Run 级模型调用预算账（估算/实际/差额） | `platform_run_budget_accounts` + `platform_model_call_budget_ledger` | `agent_platform/quotas/run_ledger.py:54-77`、`:210-317` |

写入路径只有一条：`platform_quota_settle()` 原子函数在结算预占的同一事务里 `INSERT INTO platform_usage_ledger`（`016:156-201`，插入在 `:188-196`）。服务层入口是 `QuotaService.settle_run`（`agent_platform/quotas/service.py:459-488`），装配入口是 Harness 装饰器（`agent_platform/quotas/harness.py:223-235`）。

**关键缺口**：表里有 `task_id` 列（`016:50`），函数也有 `p_task_id` 形参（`016:159`），但调用方传的是 `NULL`：

- `agent_platform/quotas/postgres.py:133-139` —— 占位串第 9 个参数固定写 `NULL`，即 `p_task_id`；
- `agent_platform/quotas/service.py:114-130` —— `UsageEvent` 数据类没有 `task_id` 字段；
- 因此 `GET /quotas/usage` 的返回里也没有任务维度（`agent_platform/api/quotas.py:194-210`）。

结论：**成本账目前只能按 run / model / project / agent 归因，无法按任务归因**；首页要展示「这件事花了多少钱」必须补这一条。

另外两处现状边界要写清，避免契约被误读为“成本能力已完成”：

- `docs/architecture/配额用量报告API.md:12-16` 已声明：预算服务、Worker 全路径扣减、账单导入与差异对账“仍未完成”，该报告 API 不代表能力完成；
- 财务账与成本账**禁止互写**，`agent_platform/finance/ledger.py:3-7` 与 `agent_platform/api/finance.py:3-4` 都明确写了这一点。

### 1.2 现金账（公司真实现金流水）落在哪

| 事实 | 证据 |
|---|---|
| 两表：`platform_finance_ledger`（账本，`current_balance numeric(18,2)`）+ `platform_finance_entries`（流水，`amount numeric(18,2) CHECK > 0`） | `111_finance_ledger.sql:10-41` |
| 余额唯一写入方是数据库触发器 `platform_finance_apply_entry` | `111_finance_ledger.sql:50-80` |
| 114 补 `opening_balance`、`ledger_kind='company_finance'`、`idempotency_key`、`reverses_entry_id`、`approval_id`、`source`、`recorded_by`；凭证改可空 | `114_company_finance_ledger.sql:12-42` |
| 幂等唯一索引 `(tenant_id, ledger_id, idempotency_key)`、冲正唯一索引 `(tenant_id, ledger_id, reverses_entry_id)` | `114:71-76` |
| 追加不可改：`BEFORE UPDATE` 触发器只允许 `proof_file_id` 从 NULL 变有值 | `114:88-122` |

### 1.3 事件如何写入

统一走**事务内 Outbox**，不是直接发消息：

- 表结构 `platform_outbox(tenant_id, event_id, topic, payload, ...)`，`UNIQUE (tenant_id, event_id)` 即事件级幂等（`001_platform_core.sql:127-141`）；
- 任务终态事件在状态迁移的同一事务里写入，`event_id` 用 `uuid5(...)` 确定性生成 + `ON CONFLICT DO NOTHING` 去重（`agent_platform/runtime/postgres_lifecycle.py:410-426`），落到 `platform_task_events`（`117_task_events.sql:5-16`，`UNIQUE (tenant_id, task_id, run_id, event_type)`）；
- 其它业务事件同模式：记忆抽取 `postgres_lifecycle.py:443-452`，黑板事件 `agent_platform/blackboard/postgres_repository.py:111`；
- 消费端幂等靠 `platform_event_receipts(tenant_id, consumer_name, event_id)` 主键 + `status` 租约（`002_event_receipts.sql:2-17`）。

**关键缺口**：`platform_task_events.event_type` 的 CHECK 只有 `task.completed` / `task.failed`（`117:10`），**没有任何“排期变更”事件承载位**。全仓检索 `task.schedule` / `schedule.update` 只命中文档，无实现。

### 1.4 租户隔离怎么做

- **没有数据库 RLS**：对 `agent_platform/storage/postgres/` 下全部 142 个 `.sql` 迁移检索 `ROW LEVEL SECURITY` / `CREATE POLICY` 无任何命中。隔离完全靠「每条 SQL 都带 `tenant_id` 谓词 + 服务端从 Principal 推导租户」。
- 三个入口的写法一致，都可作为契约的既有范式：
  - 财务：`api/finance.py:39-45`（取 `request.state.identity.principal`）、`:253`（所有读写传 `actor.tenant_id`）；
  - 配额：`api/quotas.py:29-36`、`:50-53`；
  - 任务：`api/workbench.py:144-155`（`task_context` 校验 `service.tenant_id == principal.tenant_id`，不一致 403）。
- 原则写在 `api/identity_context.py:14`：`"Resolve resource access from persisted RBAC, never from request-supplied IDs."`

契约因此必须写明：**`tenant_id` 不进请求体、不进查询参数；跨租户 ID 一律 404（不泄露存在性）**。

### 1.5 金额用什么类型

| 域 | 列类型 | 币种 | 传输形态 | 证据 |
|---|---|---|---|---|
| 现金账 | `numeric(18,2)` | CNY（`currency char(3) DEFAULT 'CNY'`） | 字符串、固定 2 位（`f"{value:.2f}"`） | `111:14,16,28`；`api/finance.py:48-49`；`finance/ledger.py:29-30,188-217`（拒 float、超 2 位小数报错） |
| 成本账 | `numeric(20,8)` | 列名即 `*_usd`，表无 currency 列 | 字符串、**不定长**（`str(event.cost_usd)`） | `016:10,13,27,56`；`api/quotas.py:205` |
| 任务视图 | 从 `usage` JSON 反推（`cost_usd` / `estimated_cost_usd` / `total_cost_usd`） | 口径 USD（沿用 harness 结算单位） | **float**（`float(usage[key])`） | `runtime/workbench_tasks.py:123-133`、`:161` |

两处不一致必须在契约里定死：成本金额要**定长 8 位**，任务视图的 `cost_usd` 不能再是浮点。

### 1.6 时间字段现在是什么语义

| 字段 | 类型 | 语义 | 证据 |
|---|---|---|---|
| `platform_runs.created_at / started_at / finished_at` | `timestamptz` | 创建 / 实际开始 / 实际结束，`created_at` **不等于**计划开始 | `001:55-57` |
| `platform_runs.scheduled_at` | `timestamptz` | 计划开始；NULL = 不排期（按创建时间尽快） | `115_run_schedule.sql:5-11` |
| `platform_runs.due_at` | `timestamptz` | 硬截止；NULL = 无截止；`CHECK due_at > scheduled_at` | `115:9-11` |
| `platform_usage_ledger.occurred_at / recorded_at` | `timestamptz` | 业务发生时刻 / 入账时刻，两者分离 | `016:59-60` |
| `platform_finance_entries.entry_date` | `date` | 记账日（人类自然日），**不是时刻** | `111:26` |
| `platform_finance_entries.created_at` | `timestamptz` | 入账时刻 | `111:34` |

写入侧已强制 UTC 归一 + 必须带偏移：

- `runtime/workbench_tasks.py:103-120`：`_utc()` 要求 `tzinfo` 非空并 `astimezone(timezone.utc)`，且 `due_at <= scheduled_at` 直接抛错；
- `runtime/postgres_lifecycle.py:27-31`：同一套归一；
- `api/workbench.py:101-112`：HTTP 入参无偏移直接 422，`Z` 会被替换为 `+00:00`。

读取侧回显：`_json_value()` 对 `datetime` 直接 `isoformat()`（`runtime/workbench_tasks.py:91-100`），`timestamptz` 出库带偏移（`+00:00`）。

**因此“计划日”当前不是一个字段，而是 `scheduled_at` 的一个展示派生量**；这是契约要显式化的地方。

---

## 2. 账本（ledger）API 契约

### 2.1 定位与边界

1. **两本账不合并**：现金账 `platform_finance_*`（真实资金）与成本账 `platform_usage_ledger`（模型用量估算/对账）保持独立表、独立写入方，禁止双向隐式写入（沿用 `finance/ledger.py:3-7`）。
2. **提供一个只读统一读模型** `/api/platform/v1/ledger/*`，用 `book` 判别来源，供首页「账」一处取数；`book` 只接受 `company|cost|all`，默认 `all`，其它值 422；成本账**没有** HTTP 写入口。
3. 写入口只保留现金账现有路由（`/finance/*`），语义完全沿用 B2-05。
4. 跨币种**不做合计**：CNY 与 USD 各自汇总，禁止引入汇率或“折合人民币”字段。

### 2.2 资源与字段

`ledger_entry`（统一读模型，非新表）：

| 字段 | 类型 | company（现金账） | cost（成本账） |
|---|---|---|---|
| `entry_id` | string(uuid) | `platform_finance_entries.entry_id` | `platform_usage_ledger.event_id` |
| `book` | `"company" \| "cost"`（所有 item 必带） | `company` | `cost` |
| `ledger_id` | string \| null | `main` 等 | `null` |
| `direction` | `"income" \| "expense"` | `type` 原值 | 恒为 `expense` |
| `entry_date` | `YYYY-MM-DD` | 业务日（`platform_finance_entries.entry_date`） | `null` |
| `occurred_at` | `timestamptz`（ISO-8601 带偏移） | 业务日 `entry_date` 的 00:00（`Asia/Shanghai`）转 UTC | 实际发生时刻（UTC） |
| `amount` | string | 固定 2 位 | 固定 8 位 |
| `currency` | `"CNY"` / `"USD"` | `ledger.currency` | 常量 `USD`（无列，见 L9） |
| `category` | string | `category` | `model_key` |
| `description` | string \| null | `description` | `null` |
| `source` | enum | `manual/agent/reversal/import`（`114:50-54`） | `estimated/provider_reported/reconciled`（`016:58`） |
| `refs.run_id` | string \| null | `run_id`（text） | `run_id`（uuid） |
| `refs.task_id` | string \| null | 无（当前不落） | `task_id`（当前恒 NULL，见 L6） |
| `refs.agent_id` | string \| null | `agent_id` | `agent_id` |
| `refs.project_id` | string \| null | 无 | `project_id` |
| `refs.approval_id` | string \| null | `approval_id` | `null` |
| `refs.reverses_entry_id` | string \| null | `reverses_entry_id` | `null` |
| `refs.proof_file_id` | string \| null | `proof_file_id` | `null` |
| `refs.reservation_id` | string \| null | `null` | `reservation_id` |
| `refs.price_card_version` | string \| null | `null` | `price_card_version` |
| `metrics` | object \| null | `null` | `{input_tokens,output_tokens,total_tokens,tool_calls,runtime_ms,storage_bytes}` |
| `idempotency_key` | string \| null | 有（`114:28`） | `null`（系统写入，靠 `reservation_id UNIQUE` 至多一次，`016:44`） |
| `recorded_by` | string \| null | `recorded_by` | `null` |
| `created_at` | ISO-8601 | 流水入库时刻 | `recorded_at`（**仅展示，不参与排序**；排序见 2.5） |

`refs` 为对象而非平铺字段：两本账的引用集合不同，平铺会让前端出现大量“永远为 null”的键。

`occurred_on` 不再是 item 字段：日粒度由 company 的 `entry_date` 承担，跨源日切由 `summary` 按 `Asia/Shanghai` 完成；company 的 `occurred_at` 统一取业务日 00:00（`Asia/Shanghai`）转 UTC，因此同一天的现金流水在时间轴上落同一点，同日内的先后由游标内部键的 `created_at` 与 `entry_id` 决定（见 2.5）。

### 2.3 只追加、不可改删

| 规则 | 现状 | 判定 |
|---|---|---|
| 现金流水只能新增；更正必须新增反向流水并写 `reverses_entry_id`，同一原流水只允许被冲正一次 | `114:74-76` 唯一索引；`finance/ledger.py:469-492` | 沿用 |
| 现金流水唯一允许的字段更新是 `proof_file_id` 从 NULL 变有值 | `114:88-122` 触发器；`api/finance.py:435-450` | 沿用 |
| 成本用量行 UPDATE/DELETE 一律抛异常 | `016:83-92` 触发器 + `REVOKE` | 沿用 |
| 成本更正 = 新增 `source='reconciled'` 的对账记录，不改历史行 | `016:69-80`、`quotas/postgres.py:184-238` | 沿用 |
| 账本 API 不提供 `PUT` / `DELETE` / 批量改金额 | 现状即无 | 沿用，并写进契约作为红线 |

### 2.4 幂等键

- **写入口必填** `Idempotency-Key` 请求头或 body `idempotency_key`，二选一且冲突返回 400（现状 `api/finance.py:344-350`）。
- 键长 1..200（库级 CHECK `114:38-42`；服务层 `finance/ledger.py:397-399`）。
- 唯一性由 `(tenant_id, ledger_id, idempotency_key)` 部分唯一索引保证（`114:71-73`），**不是**进程内缓存。
- 同键同体 → 返回原流水，`idempotent_replay: true`，**HTTP 仍为 201**（沿用现状 `api/finance.py:410-414`；不改成 200，避免前端分支）。
- 同键不同体 → 409（`finance/ledger.py:419-423`）。
- 成本账不接受客户端幂等键：写入只发生在 `platform_quota_settle` 内，`reservation_id UNIQUE`（`016:44`）+ 函数内 `status='settled'` 分支（`016:181-186`）构成天然幂等。
- 通用幂等中间件 `agent_platform/api/idempotency.py` **当前未挂载**（`api/app.py` 全文无引用），本契约不并入，避免出现第二套幂等语义。

### 2.5 游标分页

- **只允许游标，不接受 `offset` / 页码**；`limit` 1..200，默认 50。
- `book` 三档的排序键（均 DESC）：
  - `company`：`(entry_date, created_at, entry_id)`；
  - `cost`：`(occurred_at, recorded_at, entry_id)` —— 成本表无 `created_at`，用 `recorded_at` 做 tiebreak。该列 `NOT NULL DEFAULT now()`（`016:60`），`platform_quota_settle` 插入时不显式赋值（`016:188-196`），且表上有 `BEFORE UPDATE OR DELETE` 拒绝触发器（`016:83-92`），因此它**就是插入时刻且不可改**，与 company 的 `created_at` 同一语义；`occurred_at` 仍是实际发生时刻，两者不互相替代。注意 `now()` 是事务开始时间，同一事务内一次写多行会共享同一个 `recorded_at`，此时由 `entry_id` 定序；
  - `all`：`(occurred_at, 本账插入时刻, book, entry_id)`，其中“本账插入时刻”company 取 `created_at`、cost 取 `recorded_at`；`book` 参与排序是为了在两源时间戳完全相等时给出稳定的跨源次序（`company` < `cost`）。
- **游标对客户端不透明**：客户端只做回传，不得解析、拼接或改写。内部键按档位为：`company = (entry_date, created_at, entry_id)`、`cost = (occurred_at, recorded_at, entry_id)`、`all = (occurred_at, 本账插入时刻, book, entry_id)`；编码与解码只在服务端（复用 `api/public_contract.py:107-126`，`entry_id` 以字符串写入 JSON，避免 UUID 类型歧义）。
- 现金账现有 SQL 是 `(entry_date, entry_id) < (…)` 的行值比较（`finance/postgres.py:294-307`），统一读模型要扩成三列行值比较；索引 `114:77-78` 覆盖 `(tenant_id, ledger_id, entry_date DESC, entry_id DESC)`，`created_at` 档为同日内的稳定补充。成本侧现有索引只到 `(tenant_id, occurred_at DESC)`（`016:63-66`），`recorded_at` 档需要在 `occurred_at` 相同的极小区间内排序，键集规模由 `limit` 约束，可接受。
- 成本侧**当前没有游标**：`quotas/postgres.py:262-272` 是 `ORDER BY occurred_at,event_id LIMIT`，`api/quotas.py:194-210` 只有 `limit`。这是 L7 的变更点，改造后排序键按上面 `cost` 档对齐（补 `recorded_at` 一档）。
- `all` 的合并实现：两源各按自身键取 `limit+1`，再按 `all` 键归并；游标只需回传最后一条的 `all` 键，服务端据此对两源分别做 `<=` 裁剪。不允许“先全量拉取再内存分页”。

### 2.6 租户由服务端推导

- 请求**不得**包含 `tenant_id`（出现在 query/body → 400）。
- 服务端取 `Principal.tenant_id`（`api/finance.py:39-45`、`api/quotas.py:29-36`）。
- 跨租户资源 ID 一律 404，不区分「不存在」与「无权限」。
- 所有 SQL 必须显式带 `tenant_id`（无 RLS 兜底，见 1.4）；新增读模型同样必须带，且要有跨租户用例。
- 响应可回显 `tenant_id`（现状 `/quotas/usage` 返回，`api/quotas.py:201`），但前端不得把它当鉴权依据。

### 2.7 金额精度与币种口径

| 规则 | 现金账 | 成本账 |
|---|---|---|
| 存储 | `numeric(18,2)` | `numeric(20,8)` |
| 传输 | 字符串，`^\d+\.\d{2}$` | 字符串，`^\d+\.\d{8}$` |
| 币种 | `CNY`，仅此一种（`finance/ledger.py:342-344`） | `USD` 常量（列名即 `*_usd`，无 currency 列） |
| 禁止 | JSON number、科学计数法、负数金额（方向用 `direction` 表达） | 同左 |
| 汇总 | 只加 CNY | 只加 USD |
| 舍入 | `quantize(0.01)` 后落库 | 落库已 8 位；读模型 `f"{v:.8f}"` |

`/ledger/summary` 的 `from` / `to` 一律按 `Asia/Shanghai` 自然日切分（闭区间）：company 直接按 `entry_date` 过滤；cost 按 `occurred_at AT TIME ZONE 'Asia/Shanghai'` 归日。汇总只做同币种相加，**不产出跨币种合计**，也不引入汇率。

### 2.8 端点清单

| 方法 | 路径 | 权限 | 说明 | 状态 |
|---|---|---|---|---|
| GET | `/ledger/entries` | `finance.read` + `quota.read` | 统一账目流（`book=company\|cost\|all`） | **新增（L5）** |
| GET | `/ledger/summary` | 同上 | 分币种汇总（CNY / USD 各一块，不合并） | **新增（L5）** |
| GET | `/finance/ledgers` | `finance.read` | 列账本 | 沿用 |
| POST | `/finance/ledgers` | `finance.write` | 建账本（幂等） | 沿用 |
| GET | `/finance/ledgers/{ledger_id}/entries` | `finance.read` | 现金流水分页 | 沿用 |
| POST | `/finance/ledgers/{ledger_id}/entries` | `finance.write` | 记账；支出无审批 → 202 + 审批单 | 沿用 |
| PATCH | `/finance/ledgers/{ledger_id}/entries/{entry_id}/proof` | `finance.write` | 后补凭证（仅 NULL→值） | 沿用 |
| POST | `/finance/ledgers/{ledger_id}/entries/{entry_id}/reverse` | `finance.write` | 冲正 | 沿用 |
| GET | `/finance/summary` | `finance.read` | 现金账汇总 | 沿用 |
| GET | `/quotas/usage` | 读权限 | 成本明细（补游标，L7） | 沿用 + 变更 |
| GET | `/quotas/usage/summary` | 读权限 | 成本汇总（按来源/模型/项目/Agent） | 沿用 |
| GET | `/runs/{run_id}/budget-usage` | 读权限 | Run 级预算与逐次调用账（语义见 2.11） | 沿用 + 变更（补回退分支与 `source`） |

状态码：400 参数冲突 / 401 未认证 / 403 无权限 / 404 不存在或跨租户 / 409 幂等冲突、重复冲正、重复后补 / 422 校验失败 / 503 审计或存储不可用。

### 2.9 与「成本」的边界（防止被合并）

| 维度 | 账（现金） | 成本（模型用量） |
|---|---|---|
| 含义 | 真实资金收支 | Token/调用费用估算与对账 |
| 表 | `platform_finance_*` | `platform_usage_ledger` 等 |
| 写入口 | 人/Agent + 审批 | 仅 `platform_quota_settle` |
| 币种 | CNY | USD |
| 能否互写 | 禁止 | 禁止 |

若要把 AI 成本计入财务，只能走**显式人工入账**（`source='manual'` 的支出流水），不做隐式联动。

### 2.10 游标边界（只追加账本 + 非单调主键的固有边界）

`platform_finance_entries.entry_id` 是 `uuid`（`111:24`，`DEFAULT gen_random_uuid()`），**不是序列**；`platform_usage_ledger.event_id` 同理（`016:43`）。这带来一个必须写清的边界：

- keyset 分页只能保证“按当前排序键有序”，不能保证“新写入一定排在游标之后”。只有当新行与游标键的**第一档完全相等**（company 同 `entry_date`、cost 同 `occurred_at` 微秒）时才可能落到游标之前：此时第二档 `created_at` / `recorded_at` 相同、而 `entry_id` 是随机 uuid，可能小于游标里的 `entry_id`，后续翻页看不到它。
- 这是**只追加账本配非单调主键的固有边界**，不是实现缺陷；换成 offset 分页只会更糟（既有重复又有跳过），因此不回退 offset。
- **残余风险收窄为“同一微秒的并发写入”**：`recorded_at = now()` 取的是事务开始时刻，长事务可能拿到更早的 `recorded_at`，但只要它的 `occurred_at` 更晚，排序仍在游标之后、不会漏；真正漏行要求 `occurred_at` 与游标**完全相等**且插入时刻/`entry_id` 更小，即同一微秒内的并发写入（含同一事务内一次写多行共享 `recorded_at` 的情形）。跨日现金流水、跨微秒成本事件不受影响。
- 契约要求：① 客户端翻页结束后如需“条数对得上”，以 `/ledger/summary` 的 `entry_count` 对账，不以翻页条数为准；② 服务端必须把游标里的 `entry_id` 原样参与比较，不得用插入时刻近似截断；③ 前端不得假设“第 N 页之后不会出现更早的条目”。

### 2.11 `GET /runs/{id}/budget-usage` 的语义

该端点回答“这个 Run 花了多少、还剩多少”，但它**不是**第二本账。契约：

1. **有 run 预算账户则读账户**：`platform_run_budget_accounts` 存在该 `(tenant_id, run_id)` 时，返回账户快照与逐次调用明细（`quotas/run_ledger.py:210-317`；HTTP 现状 `api/runs.py:232-264`）。账户含 `max_tokens / max_cost_usd / reserved_* / actual_* / remaining_* / overrun_reason`。
2. **否则回退成本账**：无账户时，回退为「`platform_usage_ledger` 中该 run 的聚合」+「同 tenant 未过期的活跃配额预留」（`platform_quota_reservations.status='active'` 且租约未过期，`016:19-41`、`agent_platform/quotas/postgres.py:289-318`）。回退分支的 `max_*` / `remaining_*` 一律为 `null`。
3. **`null` 的语义是“未由 run 预算核算”**，不是 0，也不是无限额度。消费方不得把 `null` 当 0（会误判超支）或当无上限（会绕过治理）。
4. **`source` 必填**，值域 `run_budget_ledger | quota_usage_ledger`，与上面两条分支一一对应，客户端据此决定是否展示“剩余额度”。
5. **账本是唯一事实源，账户是投影**：`platform_usage_ledger` 是事实，`platform_run_budget_accounts` 是其上的预算投影。两者不一致时**以账本为准**，并且必须**报出不一致**（响应带 `ledger_mismatch: true` 与差额字段），不允许静默取账户值把账做平。
6. **硬性 run 预算（调用前 `reserve` / 调用后 `settle` 的强约束）不在本轮**；本端点只负责“读”，不对执行链路做准入拦截。

现状差距：`api/runs.py:235-249` 只有账户分支，未配置账本时直接 404，**没有回退分支**；`max_*`/`remaining_*` 也从不返回 `null`。因此第 2、3、4、5 条属于**需要变更**（L12），第 1、6 条沿用。

### 2.12 治理约束：财务严格审批只能收紧

`AGENT_PLATFORM_FINANCE_STRICT_APPROVAL` 是**单向收紧**开关，契约如下：

1. 该开关**只能收紧**：关闭时保持现状；打开时只允许在现状之上加严，**不得放宽任何既有审批要求**。除第 2、3、4 条外，打开该开关不改变任何其它语义。
2. 打开后**禁用「单可用审批人」自批**：当租户内只有一名具备 `finance.approve` 的主体时，不允许该主体审批自己发起的支出，支出保持 `pending`，直到有第二名审批人加入。
3. **不得引入任何允许自批的开关**：不新增、不接受通过环境变量/租户配置/API 参数把自批打开；「审批人不得为申请人」在打开该开关后是硬约束，不提供例外口。
4. **每次单审批人自批都要落审计并记录原因**：即开关关闭期间若发生“申请人 = 审批人”的支出审批，必须写一条审计（含 `approval_id`、`entry_id`、`actor_id`、`requested_by`、`decided_by`、`reason`），原因字段非空；审计写失败时审批不得生效。
5. 该约束与 B2-05 §5.2「审批人不得自审」一致，只是把“单自然人租户怎么办”从**配置问题**升级为**显式开关 + 审计**问题。

现状：全仓检索 `AGENT_PLATFORM_FINANCE_STRICT_APPROVAL` 无任何命中，代码中尚未实现该开关；本条为**新增契约**（L13），实现前不得对外宣称已具备该能力。

---

## 3. 任务「计划日 / 截止日」契约

### 3.1 类型：是时刻，不是日期

`planned_date` 不入库；唯一物理字段是 `scheduled_at timestamptz` 与 `due_at timestamptz`（`115:5-11`）。

选时刻而非日期的硬理由（都是现有执行链路的依赖）：

1. worker 领取条件直接比较时刻：`AND (scheduled_at IS NULL OR scheduled_at<=now())`（`runtime/postgres_lifecycle.py:505-514`）；
2. 领取排序依赖 `COALESCE(scheduled_at, created_at)`（`postgres_lifecycle.py:514`）；
3. 逾期判定按 `due_at < now()`（`postgres_lifecycle.py:250`）。

若把列改成 `date`，上述三处都要在 SQL 里拼装 `00:00` 或 `23:59`，等于把隐式约定塞进索引条件，且无法表达“今天下午三点前”。

### 3.2 「计划日」= 服务端派生字段

- 响应新增只读字段 `planned_date`（`YYYY-MM-DD`）：`scheduled_at` 在 `Asia/Shanghai` 下的日历日；`scheduled_at` 为 NULL 时 `planned_date` 也为 NULL。
- **不接受写入**：请求体出现 `planned_date` → 422（避免“日期”和“时刻”两个真相源）。
- 计算在服务端完成（`ZoneInfo("Asia/Shanghai")`），不由前端猜；前端只做渲染。

### 3.3 时区

| 规则 | 说明 | 现状 |
|---|---|---|
| 存储 | `timestamptz`，写入前 `astimezone(UTC)` | 已实现（`workbench_tasks.py:107-117`；`postgres_lifecycle.py:27-31`） |
| 传输 | 必须带偏移（`+08:00` / `Z`）；无偏移 422 | 已实现（`api/workbench.py:101-112`） |
| 响应 | 一律带偏移的 ISO-8601（`timestamptz` 出库即带） | 已实现（`workbench_tasks.py:91-100`） |
| 展示 | 前端按 `Asia/Shanghai` 渲染 | 前端约定（`task-model.ts:67-68` 只存字符串） |
| “今天” | 以 `Asia/Shanghai` 自然日为准 | 部分实现（见 S5） |

### 3.4 可空语义

| 值 | 含义 | 不得解释为 |
|---|---|---|
| `scheduled_at IS NULL` | 未排期（尽快领取） | 0、epoch、`created_at`、`available_at` |
| `due_at IS NULL` | 无硬截止 | “今天到期”、`scheduled_at + 1 天`、`now()` |
| `planned_date IS NULL` | 未排期（派生结果，不可写） | 今天 |
| PATCH 缺字段 | 不改 | 清空 |
| PATCH 显式 `null` | 清空该字段 | 不改 |

两者**不互相填充**：只给 `due_at` 合法，`scheduled_at` 保持 NULL（`115:2` 注释、`workbench_tasks.py:106`）。也不写 `now()` 冒充“已排期”。

### 3.5 校验规则

| 场景 | 结果 | 现状 |
|---|---|---|
| 两者都给且 `due_at <= scheduled_at` | 422 | 已实现（`workbench_tasks.py:118-119`、库级 CHECK `115:9-11`） |
| 时间无偏移 | 422 | 已实现（`api/workbench.py:110-111`） |
| 任务已终态（`succeeded/failed/cancelled/timed_out`） | 409 | 已实现（`postgres_lifecycle.py:281-287` 的 WHERE 子句） |
| `running` / `paused` 改 `scheduled_at` | 409 | **未实现**（只排除了终态）→ S9 |
| `scheduled_at` 在过去 | 允许落库，响应回显 `scheduled_in_past: true` | **未实现** → S8 |
| 请求体含 `planned_date` | 422 | 未实现 → S10 |
| `limit` 越界 / `due` 非法枚举 | 422 | 枚举校验机制已实现（`api/workbench.py:161-164`）；新增 `unscheduled` / `none` 需扩枚举 |

### 3.6 变更留痕（原值 / 新值 / 修改人）

**必须新增**，这是当前最实的 P0 合规缺口：排期 PATCH 直接 `UPDATE` 两列（`postgres_lifecycle.py:281-285`），全链路无任何审计写入；`platform_task_events` 的 CHECK 也不允许 `task.schedule.update`（`117:10`）。

契约：

- 每次成功变更写一条审计：`action='task.schedule.update'`，`subject_id=task_id`，`actor_id` 取 Principal；
- `detail` 必须含：`before{scheduled_at,due_at,planned_date}`、`after{…}`、`changed_fields[]`、`run_id`、`request_id`；
- 落点选 `platform_identity_audit`（`005_identity_tenant_auth.sql:220-229` 有 `detail jsonb`，`011_audit_append_only.sql:22-39` 已把该表设为 append-only 并撤销 UPDATE/DELETE）；
- **不改 117 的 CHECK**：`platform_task_events` 是“终态一次”的通知流（`117:1-3` 注释），把变更事件塞进去会污染重放语义与去重键；
- 审计写失败必须阻断变更并返回 503（复用财务入口已有的 fail-closed 写法，`api/finance.py:207-218`）；
- 变更与审计同一事务：先写审计，再 UPDATE；UPDATE 影响 0 行时整体回滚（覆盖“终态并发”的竞态）。

### 3.7 端点与字段

`POST /api/platform/v1/workbench/tasks`（沿用，`api/workbench.py:191-281`）：

```json
{ "agent_id": "finance", "input": { "prompt": "整理本周账单" },
  "scheduled_at": "2026-12-17T09:00:00+08:00",
  "due_at": "2026-12-17T18:00:00+08:00",
  "idempotency_key": "…" }
```

- 缺省回 `null`，键不可省略；幂等重放返回原任务与原排期，不重算（`api/workbench.py:212-221` 已有按 idempotency_key 的短路）。

`PATCH /api/platform/v1/workbench/tasks/{task_id}/schedule`（沿用）：

```json
{ "scheduled_at": "2026-12-18T09:00:00+08:00", "due_at": null }
```

- 缺字段不改、显式 `null` 清空（已实现，`api/workbench.py:312-321`）；
- 只改排期，不改 `input/output/status/priority/dispatch_ready`，不重排队（`postgres_lifecycle.py:281-285` 只 SET 两列 + `updated_at`）；
- 返回完整任务视图（含 `planned_date`、`is_overdue`）。

`GET /api/platform/v1/workbench/tasks?due=today|overdue|unscheduled|none`（沿用 + 修正口径）：

- `due=today`：未终态，且命中**两条独立腿**之一——计划日腿：`scheduled_at` 落在 `Asia/Shanghai` 当日；截止日腿：`due_at` 落在当日。两腿互不替代：`scheduled_at IS NULL` 的任务只是不通过计划日腿进入，`due_at` 在今天时仍应通过截止日腿进入。
- `due=overdue`：`due_at IS NOT NULL AND due_at < now()` 且未终态。
- `due=unscheduled`：`scheduled_at IS NULL`（与 `planned_date IS NULL`、`unscheduled_count` 同一口径）；**不是** `due_at IS NULL`。
- `due=none`：`due_at IS NULL`，用于「没有截止日」的筛选。它与 `due=unscheduled` 是两个不同问题，可同时成立（既未排期又无截止），不得互相替代或合并成一个参数。**非 P0：只保留定义，后续开放；当前不实现，服务端按非法枚举处理（422）。**
- `matched_by`：**仅列表接口、仅 `due=today`、item 级**字段，取值 `planned_date | due_at | planned_date+due_at`（三选一）。详情 `GET /tasks/{task_id}` 与其它过滤条件（`overdue` / `unscheduled` / `none` / 不带 `due`）**不返回该键**（键不出现，不是 `null`）。
- `is_overdue`：列表与详情都返回，**读时计算、不落库**；`due_at IS NULL` 时为 `false`。判定必须与 `due=overdue` **共用同一个未终态集合与同一个判定函数**（单一实现，禁止两处各写一份）；未终态集合 = `status NOT IN ('succeeded','failed','cancelled','timed_out')`。
- `unscheduled_count` 口径 = `scheduled_at IS NULL`。
- 排序：`due=today` 按 `COALESCE(scheduled_at, due_at, created_at)` 升序；`due=overdue` 按 `due_at` 升序；`due=unscheduled` / `due=none` 按 `created_at DESC`。

### 3.8 与 `available_at` 的边界

`platform_tasks.available_at timestamptz NOT NULL DEFAULT now()`（`028_task_center_interventions.sql:20`）是**旧任务队列的系统调度量**（失败退避会改写它），生产任务路径不读它、也不新增它。契约维持 B2-03 的结论：只认 `platform_runs` 上的 `scheduled_at`，不迁移、不双写、不做视图映射。

### 3.9 事实订正（实现变更登记）

本契约前几版对“计划日 / 未排期”的现状描述已过期，以本节为准：

| 项 | 改动前 | 现在 |
|---|---|---|
| `planned_date` 派生源 | 由 `due_at` 派生（原 `workbench_tasks.py:186`） | 由 `scheduled_at` 派生（`workbench_tasks.py:214`） |
| `unscheduled_count` 口径 | `due_at IS NULL`（原 `postgres_lifecycle.py:273`） | `scheduled_at IS NULL`（`postgres_lifecycle.py:263-266`、`:286`） |

`is_overdue` 与 `due=overdue` 共用同一段判定 SQL `_OVERDUE_SQL`（`postgres_lifecycle.py:15-18`），终态集合为 `succeeded / failed / cancelled / timed_out`；两处不得各写一份。

> 行号取自后端实现分支。本仓库当前检出为基线 `071272a`，尚未包含该提交，因此“现在”列的行号无法在本工作区直接复验。

---

## 4. 逐条判定：沿用现状 / 需要变更 + 影响面

### 4.1 账本

| 编号 | 条目 | 判定 | 影响面（后端 / 前端 / 迁移） |
|---|---|---|---|
| L1 | 现金账资源、字段、幂等、游标、租户推导、CNY 2 位金额 | **沿用** | 无。B2-05 已落地：`111`/`114`、`finance/ledger.py`、`api/finance.py` |
| L2 | 支出必须审批、收入免审批；审批绑定 `action_hash` | **沿用** | 无（`api/finance.py:351-389`、`finance/ledger.py:282-296`） |
| L3 | 现金账 append-only + 冲正 + 凭证单列更新 | **沿用** | 无（`114:88-122`） |
| L4 | 成本账 append-only + 对账不改历史 | **沿用** | 无（`016:83-92`、`quotas/postgres.py:184-238`） |
| L5 | 新增只读统一读模型 `GET /ledger/entries`、`GET /ledger/summary` | **需要变更（新增）** | 后端：新增 1 个 router + 2 个端点，复用 `finance/postgres.py` 与 `quotas/postgres.py` 的读方法；不改表。前端：首页「账」改调单口，`features/quality-cost` 与 `features/finance` 各自页面保留。迁移：无 |
| L6 | 成本条目补 `task_id` 归因（`"这件事花了多少钱"`） | **需要变更** | 后端：`UsageEvent` 加 `task_id`（`service.py:114-130`）、`settle_run` 传参（`:459-488`）、`quotas/postgres.py:133-139` 的 `NULL` 换成实参、`harness.py:223-235` 从 run 记录带出 `task_id`；SQL 已支持（`016:159,189`）不用改。前端：任务详情可显示成本。迁移：无表结构改动；历史行 `task_id` 为 NULL，用一次性回填脚本 `UPDATE … FROM platform_runs`（非迁移，需备份） |
| L7 | 成本侧游标分页 | **需要变更** | 后端：`/quotas/usage` 增加 `cursor` 入参与 `next_cursor` 出参（`api/quotas.py:194-210`），`list_usage` 加行值比较（`quotas/postgres.py:262-272`，排序键已稳定 `occurred_at,event_id`）。前端：`features/quality-cost/usage-trends.ts` 改为游标翻页。迁移：无（索引 `016:63-66` 已覆盖） |
| L8 | 成本金额定长 8 位；任务视图 `cost_usd` 去浮点 | **需要变更** | 后端：`api/quotas.py:205`、`usage_reporting.py` 输出改 `f"{v:.8f}"`；`runtime/workbench_tasks.py:123-133,161` 的 `float()` 改为字符串 + `cost_currency:"USD"`。前端：`task-model.ts:66` 的 `cost_usd?: number` 改为 `string`，调用点做展示格式化。迁移：无 |
| L9 | 成本币种口径固定 USD，不新增 `currency` 列 | **沿用** | 无（列名 `*_usd`，`016:10-13`）。读模型输出常量 `USD` |
| L10 | 财务 `run_id` 的类型/格式约束 | **需要变更（低优先）** | B2-05 §1.3 声称 114 会补 `CHECK (run_id ~ uuid)`，但 `114` 全文无该约束（仅 `:79-81` 索引），属于**文档与实现脱节**。建议新增迁移 `118` 补格式 CHECK，或由 B2-05 明确放弃该条；不影响本轮 P0 主链路 |
| L11 | 通用幂等中间件 `api/idempotency.py` | **不并入（明确不做）** | 该模块未挂载（`api/app.py` 无引用），若同时启用会与资源级幂等冲突。契约只认资源级唯一索引 |
| L12 | `GET /runs/{run_id}/budget-usage` 语义：账户分支 + 成本账回退、`source` 必填、`max_*`/`remaining_*` 可为 `null`、账本为事实源并报出投影不一致（见 2.11） | **需要变更** | 后端：`api/runs.py:232-264` 现仅账户分支、未配置直接 404，需补回退（`platform_usage_ledger` 聚合 + `platform_quota_reservations` 未过期活跃预留，`016:19-41`）与 `source` / `ledger_mismatch` / 差额字段；`max_*`、`remaining_*` 在回退分支返回 `null`。前端：Run 详情按 `source` 决定是否展示“剩余额度”，`null` 不得渲染成 0 或“无限”。迁移：无（只读，不动表） |
| L13 | `AGENT_PLATFORM_FINANCE_STRICT_APPROVAL` 单向收紧：打开后禁用单可用审批人自批、不得新增允许自批的开关、每次单审批人自批必须落审计并记录原因（见 2.12） | **需要变更（新增契约）** | 后端：新增开关解析（默认关闭）、租户内仅一名 `finance.approve` 主体时的自批拦截、`approval` 决策链路写 `detail.reason` 且非空、审计失败则审批不生效；该开关全仓检索无命中，属新增能力。前端：审批页在“仅一名审批人”时禁用自批并强制填写原因。迁移：无（复用 `platform_identity_audit.detail`，`011:22-39` 已 append-only） |

### 4.2 计划日 / 截止日

| 编号 | 条目 | 判定 | 影响面（后端 / 前端 / 迁移） |
|---|---|---|---|
| S1 | 列位置（`platform_runs`）与类型（`timestamptz`） | **沿用** | 无（`115:5-11`） |
| S2 | UTC 存储 + 传输必须带偏移 + 无偏移 422 | **沿用** | 无（`workbench_tasks.py:107-117`、`api/workbench.py:101-112`） |
| S3 | 可空语义（未排期 / 无硬截止）、不互相填充、不写 `now()` | **沿用** | 无（`115:2`） |
| S4 | `due_at > scheduled_at`、终态禁改 | **沿用** | 无（`workbench_tasks.py:118-119`、`postgres_lifecycle.py:281-287`） |
| S5 | `due=today` 口径：`scheduled_at` 或 `due_at` 命中本地日 + 逐条 `matched_by` | **需要变更** | 后端：`postgres_lifecycle.py:244-248` 现在只按 `due_at` 过滤且 `ORDER BY due_at`；需改为 `(scheduled_at 或 due_at) 落在上海当日` 并返回逐条 `matched_by`；`api/workbench.py:187` 当前把**请求参数**当 `matched_by` 回显，属语义错误，需改为条目级字段。前端：任务中心按 `matched_by` 标注“因计划日开始 / 因截止日到期”。迁移：无（索引 `115:13-19` 够用） |
| S6 | `unscheduled_count` 口径 = `scheduled_at IS NULL` | **需要变更** | 后端：`postgres_lifecycle.py:265-272` 现在统计的是 `due_at IS NULL`（等于“无截止”，与“未排期”不是一回事）。前端：日程页空态文案依赖该计数。迁移：无 |
| S7 | 排期变更留痕（`task.schedule.update`，含 before/after/actor） | **需要变更** | 后端：`reschedule_task`（`workbench_tasks.py:453-467`）与 `update_task_schedule`（`postgres_lifecycle.py:274-287`）需与审计同事务；审计写失败 503。前端：任务详情可展示“谁在何时把截止日从 A 改到 B”。迁移：无新表，复用 `platform_identity_audit`（`005:220-229`、`011:22-39`）；需确认该表已对应用账号授予 INSERT |
| S8 | `scheduled_in_past` 由服务端回显 | **需要变更** | 后端：任务视图 `_task_view`（`workbench_tasks.py:145-175`）增加该布尔字段（`scheduled_at < now()`）。前端：可去掉自算逻辑。迁移：无 |
| S9 | `running` / `paused` 禁止改 `scheduled_at`（只允许改 `due_at`） | **需要变更** | 后端：`update_task_schedule` 的 WHERE 需按状态区分可改列；或服务层先读状态再校验。前端：编辑弹窗在运行中禁用“计划开始”。迁移：无 |
| S10 | 响应新增派生 `planned_date`；请求含该字段 → 422 | **需要变更** | 后端：`_task_view` 增加 `planned_date`（`ZoneInfo("Asia/Shanghai")`），`submit/reschedule` 入参白名单拒绝该键。前端：`task-model.ts:67-68` 增补 `planned_date?: string \| null`；Gantt/列表按该字段落格。迁移：无（派生，不落库） |
| S11 | 终态集合含 `timed_out` | **沿用（改文档）** | 代码已排除 `timed_out`（`postgres_lifecycle.py:250`），与 `RunStatus.TERMINAL` 一致（`runtime/lifecycle.py:32`）。B2-03 §2.1 第 6 条写的是 `NOT IN ('succeeded','failed','cancelled')`，**少写了 `timed_out`**，应修文档而非改代码 |
| S12 | `is_overdue`：列表与详情都返回、读时计算不落库、`due_at IS NULL` 为 `false`，且与 `due=overdue` 共用同一未终态集合与同一判定函数（见 3.7） | **需要变更** | 后端：`_task_view`（`workbench_tasks.py:145-175`）增加该字段，并抽出**单一判定函数**供 `list_task_records` 的 overdue 分支（`postgres_lifecycle.py:249-251`）复用；禁止两处各写一份。前端：列表/详情直接读该字段，删掉前端自算逻辑。迁移：无（读时计算，不落库） |
| S13 | 新增 `due=unscheduled`（`scheduled_at IS NULL`）过滤值；`matched_by` 值域收紧为 `planned_date \| due_at \| planned_date+due_at` 且仅列表 + 仅 `due=today` + item 级。`due=none`（`due_at IS NULL`）**非 P0**：只保留定义，当前不实现、按非法枚举处理（见 3.7） | **需要变更** | 后端：`api/workbench.py:163` 枚举扩为 `today\|overdue\|unscheduled`（不含 `none`）；`list_task_records`（`postgres_lifecycle.py:238-263`）加 `unscheduled` 分支与排序；`matched_by` 从“回显请求参数”改为条目级三值，且详情与其它过滤条件不输出该键。前端：任务中心筛选器新增“未排期”一项，不再用“无截止”冒充“未排期”；“无截止”入口本轮不上线。迁移：无 |

---

## 5. 数据与兼容

- **无破坏性迁移**：本轮全部变更要么是新增读模型/字段，要么是修正查询口径与补齐审计；没有列类型变更、没有表重命名。
- 需要新迁移的只有 **L10**（`run_id` 格式 CHECK，建议 `118_finance_run_id_check.sql`），且它是独立的低优先项；其余变更不进迁移。
- **历史数据回填**只有一处：`platform_usage_ledger.task_id`（L6），做法是 `UPDATE platform_usage_ledger u SET task_id = r.task_id FROM platform_runs r WHERE u.tenant_id = r.tenant_id AND u.run_id = r.run_id AND u.task_id IS NULL`。该表有 append-only 触发器（`016:83-92`），回填必须由迁移/运维账号在窗口内执行并临时禁触发器，**不能由应用发起**；执行前须备份并按租户分批。
- `source`、`ledger_mismatch` 属**纯响应增量**：不新增列、不改列类型、无需迁移；客户端按“缺字段 = 旧服务端”兼容，不得因缺键报错。
- 前端兼容：`task-model.ts:67-68` 已声明 `scheduled_at/due_at` 可选，新增 `planned_date`、`cost_usd` 改字符串都属加法或类型收紧，旧页面不会拿到未定义字段就崩，但 `cost_usd` 类型变化需要同步改展示代码（`features/quality-cost`、任务详情）。

---

## 6. 本契约明确不做

1. 不把现金账与成本账合并成一张表，不做跨币种折算（L9）。
2. 不给成本账开 HTTP 写入口，不允许人工“补一笔模型成本”。
3. 不引入第二个幂等框架；不启用未挂载的 `api/idempotency.py`（L11）。
4. 不给排期加“日期型”列，不做 `planned_date` 双写（S1、S10）。
5. 不做重复任务（每天/每周）、不做按 Agent 容量排期、不做容量模型。
6. 不把排期变更写入 `platform_task_events`（会破坏终态事件的重放与去重语义，S7）。
7. 不迁移 `platform_tasks`、不给它补列。

---

## 7. 验证方式

验收证据（2026-12-17）：后端在真实 PostgreSQL 上新增 `tests/test_p0_ledger_schedule_contract_postgres_integration.py` 及相关用例，共 **41 passed**，覆盖本节 16 条条款；其中 7.2.4 含**新旧口径区分**用例（旧：`due_at` 派生 / `due_at IS NULL`；新：`scheduled_at` 派生 / `scheduled_at IS NULL`），7.2.5 含 `is_overdue` 断言。该结果**不代表已合入主干**，也不包含前端 `pnpm` 门禁与浏览器级验证；合入前仍以本清单逐条复验。

### 7.1 账本

1. 统一读模型：`book=company` 与 `book=cost` 分别只返回对应来源；`book=all` 按 `(occurred_at, 本账插入时刻, book, entry_id)` 全局有序（company 插入时刻=`created_at`、cost=`recorded_at`），翻页无重复、无跳过（造 3 页数据，比较并集）。
2. 游标：`limit=1` 逐页取完，条数等于 `entry_count`；游标不透明（客户端不解析内部键），内部键 company=`(entry_date, created_at, entry_id)`、cost=`(occurred_at, recorded_at, entry_id)`、all=`(occurred_at, 本账插入时刻, book, entry_id)`；非法 cursor 返回 400。
3. 幂等：同 `Idempotency-Key` 重放返回同一 `entry_id` 且 `idempotent_replay=true`，余额不变；同键不同体 409。
4. 只追加：对现金流水直接 `UPDATE amount` 被 `114` 触发器拒绝；`DELETE` 无接口；冲正两次 409。
5. 成本不可改：对 `platform_usage_ledger` 执行 `UPDATE` 抛 `platform_usage_ledger is append-only`（`016:83-92`）。
6. 金额：响应中所有金额为字符串且位数固定（公司 2 位、成本 8 位），无浮点、无科学计数法。
7. 租户：用租户 A 的身份请求租户 B 的 `entry_id` / `run_id` 全部 404；请求带 `tenant_id` 参数返回 400。
8. 任务成本：为一个 `task_id` 跑一次成功 Run，`GET /ledger/entries?book=cost&task_id=…` 能取到对应 `event_id`，金额与 `/runs/{id}/budget-usage` 一致。

### 7.2 排期

1. 领取：`scheduled_at = now()+1h` 的 run 不被 worker 领取；到点后被领取且只被领取一次（10 并发 worker，`SKIP LOCKED` 不变）。
2. 重试继承：手动重试生成的新 run，`scheduled_at`/`due_at` 与原 run 完全一致（`postgres_lifecycle.py:174`）。
3. 校验：`due_at <= scheduled_at` → 422；无偏移 → 422；终态 PATCH → 409；`running` 改 `scheduled_at` → 409；请求含 `planned_date` → 422。
4. 空值：不传 `scheduled_at` → 列 NULL、`planned_date` 为 null、`unscheduled_count` +1、**不通过 `due=today` 的计划日腿进入**（若 `due_at` 落在今天，仍应通过截止日腿进入）；不传 `due_at` → 不进逾期统计、`is_overdue` 恒为 `false`。
5. 今天/逾期：`due=today` 同时覆盖“计划日在今天”和“截止日在今天”，逐条 `matched_by` 正确；`due=overdue` 只返回 `due_at < now()` 且非终态（含 `timed_out` 被排除）。
6. 留痕：每次 PATCH 在 `platform_identity_audit` 新增一条 `task.schedule.update`，`detail` 含 before/after/actor/changed_fields；审计写失败时变更未生效（503）。
7. 时区：`+08:00` 与 `Z` 表示同一时刻落库一致；`planned_date` 在 `2026-12-17T00:30:00+08:00` 为 `2026-12-17`，在 `2026-12-16T23:30:00+00:00` 为 `2026-12-17`。
8. 回归：`cost_usd` 由 number 改 string 后，任务列表/详情/导出三处都不出现 `NaN` 或 `"null"`。

---

## 8. 评审待确认（需要产品/后端/前端各给一句结论）

1. L5 的统一读模型是放在新 `/ledger` 路由，还是并入现有 `/finance` 路由下加 `book` 参数？（建议新路由，避免财务权限被成本数据复用）
2. L6 的 `task_id` 回填是否接受“一次性脚本 + 禁触发器窗口”？若不接受，历史成本将永久无任务归因。
3. S7 的审计落点确认走 `platform_identity_audit`（复用 append-only），而不是扩展 `platform_task_events`。
4. S6 的 `unscheduled_count` 改口径会让现有页面数字变化（更小），需要前端确认文案是否要同步改。
5. L10 的 `run_id` 格式约束是补迁移还是改 B2-05 文档作废该条。
