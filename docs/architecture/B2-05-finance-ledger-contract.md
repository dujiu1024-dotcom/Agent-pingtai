# B2-05 财务两表契约（签字版 v1.1）

> 状态：**架构签字版 v1.1（2026-12-16）**，替代 2026-12-15 的 C6 契约草案
> 基线：`14be4ccf77e2f29237e936eb09a78ae039594211`
> 签字结论：**有条件通过**（条件见第 9 节）；表结构以 111 迁移为**唯一物理基线**
> 范围：`platform_finance_ledger` + `platform_finance_entries` 两表、HTTP 接口、权限、审计、幂等、迁移；只定契约，不含实现代码。
> 索引：[B2 契约与冻结清单索引](../plan/B2-CONTRACT-INDEX.md)
> 关联：[B2-01 落地页契约](../frontend/B2-01-landing-page-contract.md)、[D-07 财务范围](D-04-D-05-D-07-contracts.md)、[B1-05 红线守护](B1-05-redline-guard-design.md)

## 0. 签字结论与事实勘误

草案的记账模型（单式、两表、无余额表、无复式）继续有效。但草案第 0 节列的四条“现状缺口”在基线上**已过期或已反转**，签字版必须以实测为准，否则会让实现方去建已经存在的表。

| 草案原判断 | 基线实测 | 证据 | 签字版结论 |
|---|---|---|---|
| 仓库没有任何建表迁移 | **迁移已存在** | `agent_platform/storage/postgres/111_finance_ledger.sql:1-82` + `111_finance_ledger.sql.sha256`（B1-06a 引入） | 不再新建建表迁移；改为“以 111 为基线 + 追加 114 补齐” |
| 代码注释声称触发器但仓库没有触发器迁移 | **触发器已存在且生效** | `111_finance_ledger.sql:50-80`（`platform_finance_apply_entry` + `platform_finance_entries_balance`） | 余额唯一写入方 = 触发器；服务层禁止再加减余额（否则双重记账） |
| `LEDGER_ROOT` mac 硬编码路径残留 | 仍存在，且 handler 已全走数据库 | `agent_platform/tools/registry_tools.py:562`；SQL 见同文件 `591-711`、`737-885` | 保留为 B2-05 清理项（删常量与注释，不改行为） |
| 迁移校验基线 `valid:false` | 基线已修好 | `docs/plan/INTEGRATION-REPORT.md`（`valid=true`、137 迁移、137 checksum） | 新迁移必须自带 `.sha256`，且不得制造重复编号 |

代码事实（实现必须与之对齐，不能另起一套）：`ledger_create` 只写 `tenant_id/ledger_id/ledger_name/currency/opening_date`（`registry_tools.py:619-625`）；`ledger_add_entry` 强制 `proof_file_id` 必填并校验 `platform_file_assets.status='available'`（`registry_tools.py:669-696`），插入后**依赖触发器**更新余额并回读（`registry_tools.py:698-721`）。

## 1. 物理基线：111 迁移实际结构

### 1.1 `platform_finance_ledger`

| 字段 | 实际类型 / 默认 | 备注 |
|---|---|---|
| `tenant_id` | text NOT NULL，FK `platform_tenants` | 无 `ON DELETE CASCADE` |
| `ledger_id` | text NOT NULL | 无格式 CHECK |
| `ledger_name` | text NOT NULL | 无长度 CHECK |
| `currency` | char(3) NOT NULL DEFAULT `'CNY'` | 无 ISO-4217 大写 CHECK |
| `opening_date` | date NOT NULL DEFAULT `CURRENT_DATE` | 有默认值（与草案“非空无默认”不同） |
| `current_balance` | numeric(18,2) NOT NULL DEFAULT 0 | 由触发器维护 |
| `created_at` / `updated_at` | timestamptz NOT NULL DEFAULT now() | — |

主键 `(tenant_id, ledger_id)`。**没有 `opening_balance` 列。**

### 1.2 `platform_finance_entries`

| 字段 | 实际类型 / 默认 | 备注 |
|---|---|---|
| `tenant_id` | text NOT NULL | — |
| `entry_id` | uuid NOT NULL DEFAULT `gen_random_uuid()` | — |
| `ledger_id` | text NOT NULL | FK → 账本，默认 NO ACTION |
| `entry_date` | date NOT NULL DEFAULT `CURRENT_DATE` | 有默认值 |
| `type` | text CHECK IN (`income`,`expense`) | 与草案一致 |
| `amount` | numeric(18,2) CHECK > 0 | 与草案一致 |
| `category` | text NOT NULL | 无长度 CHECK |
| `description` | text，可空 | 无长度 CHECK |
| `run_id` | **text**，可空 | 无 FK；handler 插入时 `%s::uuid` 转一次再存 text |
| `agent_id` | text，可空 | — |
| `proof_file_id` | uuid **NOT NULL**，FK → `platform_file_assets(tenant_id, asset_id)` | 收入也强制凭证，与草案“支出必填、收入可空”不同 |
| `created_at` | timestamptz NOT NULL DEFAULT now() | — |

索引：`(tenant_id, ledger_id, entry_date DESC, created_at DESC)`、`(tenant_id, ledger_id, category)`。

**缺少**：`opening_balance`、`idempotency_key` 及其唯一索引、`reverses_entry_id`、`run_id` 到 `platform_runs` 的外键、`entry_id` 作为稳定游标所需的排序键。

### 1.3 与草案 DDL 的差异（逐项判定）

| 差异 | 判定 | 理由 |
|---|---|---|
| 缺 `opening_balance` | **必须补**（114） | 否则 §3.5 汇总的期初余额无来源，余额不变量不可核对 |
| 缺 `idempotency_key` + 唯一索引 | **必须补**（114） | §3.2 幂等重放是硬要求，没有唯一键无法保证 |
| 缺 `reverses_entry_id` | **必须补**（114） | §3.4 冲正唯一实现方式；没有它只能改原流水，违背 append-only |
| `run_id` text 无 FK | **补校验，暂不强制改类型** | 改类型需停机窗口与全量回填；114 先加 `CHECK (run_id IS NULL OR run_id ~ '^[0-9a-f-]{36}$')`，改类型单列后续迁移 |
| `proof_file_id NOT NULL` | **以实际为准，维持 NOT NULL** | 现有 handler 收入/支出都强制凭证；契约不得写成“收入可空”以免与实现冲突 |
| `opening_date` 有默认值 | **以实际为准，但 API 层必须显式传** | 库默认允许静默用当天日期开账，属可接受的兜底；HTTP/工具入口不得省略 |
| `currency` / `ledger_id` / `ledger_name` / `category` / `description` 无长度或格式约束 | **114 补 CHECK** | 应用层已有校验，库层补一道，避免绕过 API 的写入 |
| 账本 FK 无 `ON DELETE CASCADE` | **不改** | 账本删除本轮禁止；改成 CASCADE 会静默清账，风险更大 |

## 2. 决策：111 是基线，114 只做“补齐”

- **不改 111**：它已在基线发布并被指纹校验覆盖（`scripts/validate_migrations.py` 已对 111 记录 checksum）。修改历史迁移会让已部署环境指纹不一致。
- **新增 114**：命名 `agent_platform/storage/postgres/114_finance_ledger_contract_gaps.sql` + 同名 `.sha256`，全部 `ADD COLUMN IF NOT EXISTS` / `CREATE INDEX IF NOT EXISTS` / 幂等 `DO $$ ... $$` 包裹的约束追加，可重复执行。
- 迁移必须在空库与“已跑 111 的库”两种状态下结果一致；不得删数据、不得重命名表。
- 表名保持单数 `platform_finance_ledger` / `platform_finance_entries`，与现有代码一致。

### 2.1 迁移 114 契约级 DDL（描述，不是实现）

```sql
-- 契约描述：字段补齐
ALTER TABLE platform_finance_ledger ADD COLUMN IF NOT EXISTS opening_balance numeric(18,2) NOT NULL DEFAULT 0;
ALTER TABLE platform_finance_entries ADD COLUMN IF NOT EXISTS idempotency_key text;
ALTER TABLE platform_finance_entries ADD COLUMN IF NOT EXISTS reverses_entry_id uuid;

-- 契约描述：索引与唯一约束
CREATE UNIQUE INDEX IF NOT EXISTS uq_finance_entries_idempotency
    ON platform_finance_entries (tenant_id, ledger_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_finance_entries_timeline
    ON platform_finance_entries (tenant_id, ledger_id, entry_date DESC, entry_id DESC);

-- 契约描述：自引用与格式校验（幂等追加，重复执行不报错）
-- reverses_entry_id → platform_finance_entries(tenant_id, entry_id)
-- run_id 格式 CHECK、currency ^[A-Z]{3}$、ledger_id ^[a-z0-9][a-z0-9_-]{0,63}$、
-- category 1..64、description <= 2000、ledger_name 1..128
```

注意：`opening_balance` 补齐后，`current_balance` 与“期初 + 流水净额”的一致性需要一次性对账脚本核对；对账口径见 §4。

## 3. 余额不变量与写入方（修订草案 §1.3）

```text
current_balance = opening_balance
                + sum(income.amount)
                - sum(expense.amount)
```

**修订**：余额唯一写入方是数据库触发器（`111_finance_ledger.sql:50-80`），不是服务层。

要求：

1. 服务层 / handler **禁止**在插入流水后再 `UPDATE ... SET current_balance=...`；任何双写都算双重记账缺陷。
2. 插入流水与触发器更新余额在同一事务内；handler 插入后回读余额（现有 `registry_tools.py:714-721` 已是此模式，保持）。
3. 并发正确性由触发器内的行级 `UPDATE` 提供（同一账本行串行化），不再额外要求服务层 `SELECT ... FOR UPDATE`；若服务层需要先校验余额，必须使用与触发器一致的事务隔离。
4. 流水 append-only：撤销数据库账号对 `platform_finance_entries` 的 `UPDATE` / `DELETE` 权限；触发器保留 UPDATE/DELETE 分支仅用于 DBA 修复，不得经由应用触达。
5. 冲正 = 新增反向流水并写 `reverses_entry_id`，原流水永不删除、永不修改；同一原流水只允许一条有效冲正（唯一部分索引 `(tenant_id, reverses_entry_id) WHERE reverses_entry_id IS NOT NULL`，随 114 一并提供）。
6. 禁止任何 API 直接改 `current_balance` 或 `opening_balance`。

## 4. 对账口径

- 单据级：任一账本 `current_balance` 必须等于 `opening_balance + Σincome − Σexpense`（含冲正流水）。
- 时点级：`GET /finance/summary?from=&to=` 的 `net` 必须等于该区间流水净额；`current_balance` 必须是全量口径，不受 `from/to` 截断影响。
- 对账失败不是“展示问题”，必须阻断写入并触发告警（运维口径见 `docs/operations-runbook.md`）。

## 5. HTTP 接口契约

统一前缀 `/api/platform/v1`；身份取认证主体，**不接受客户端传 `tenant_id`**。

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/finance/ledgers` | `finance.read` | 列账本 |
| POST | `/finance/ledgers` | `finance.write` | 建账本，幂等 |
| GET | `/finance/ledgers/{ledger_id}` | `finance.read` | 账本详情与余额 |
| GET | `/finance/ledgers/{ledger_id}/entries` | `finance.read` | 流水分页（游标） |
| POST | `/finance/ledgers/{ledger_id}/entries` | `finance.write` | 人工记账 |
| POST | `/finance/ledgers/{ledger_id}/entries/{entry_id}/reverse` | `finance.write` | 冲正 |
| GET | `/finance/summary` | `finance.read` | 汇总 |

### 5.1 建账本 `POST /finance/ledgers`

```json
{ "ledger_id": "main", "ledger_name": "工作室主账", "currency": "CNY",
  "opening_date": "2026-12-01", "opening_balance": "0.00" }
```

- 201 新建；同 `(tenant_id, ledger_id)` 已存在返回 200 + 现有账本，**不覆盖余额**（与 `ledger_create` 一致，`registry_tools.py:596-616`）。
- `opening_balance` 依赖 114 落地；114 未落地前该字段必须返回 422 而不是静默丢字段。
- 金额一律字符串，禁止 JSON number；`ledger_id` 非法、币种非 3 位大写、日期非法 → 422。

### 5.2 记账 `POST /finance/ledgers/{ledger_id}/entries`

- `Idempotency-Key` 头必填（1..200），或 body `idempotency_key`，二选一，冲突 400。
- 请求：`entry_date`、`type`、`amount`（>0 字符串）、`category`、`description?`、`proof_file_id`（**必填**，与现有工具一致）、可选 `run_id`/`agent_id`。
- 账本不存在 → 404，不隐式创建。
- 凭证必须属于当前租户且 `status='available'`，否则 422（库层 FK + 应用层校验双保险，`111_finance_ledger.sql:38-40`）。
- 相同 key 重放：返回原 `entry_id` + `idempotent_replay: true`，**不重复加余额**；同 key 不同请求体 → 409。
- 响应 201 含 `balance_after`（触发器写入后回读）、`proof_file_id`、`idempotent_replay`。

### 5.3 查流水 `GET /finance/ledgers/{ledger_id}/entries`

- 过滤：`from` / `to`（ISO date 闭区间）、`type`、`category`；`limit` 1..200 默认 50；游标 `(entry_date, entry_id)`，**不接受 offset**。
- 响应 `items[]` 含 `entry_id/entry_date/type/amount/category/description/proof_file_id/proof_filename/run_id/agent_id/reverses_entry_id/created_at` 与 `next_cursor`。
- `proof_filename` 通过 `platform_file_assets` 联查，必须带 `tenant_id` 条件。

### 5.4 冲正 `POST .../entries/{entry_id}/reverse`

```json
{ "reason": "重复记账", "entry_date": "2026-12-16" }
```

- 生成反向流水：`type` 取反、金额相同、`reverses_entry_id` 指向原流水；`reason` 写入 `description` 前缀。
- 原流水不可删改；同一流水重复冲正 → 409。

### 5.5 汇总 `GET /finance/summary?from=&to=&ledger_id=`

- 返回 `currency/opening_balance/income/expense/net/current_balance/by_category[]`。
- 无数据返回 0 与空数组，并回显 `range`；不得用 0 冒充“缺失”。
- `opening_balance` 依赖 114；`current_balance` 全量口径。

## 6. 权限、审计、租户隔离

- 权限键：`finance.read`、`finance.write`；是否增加 `finance.approve` 待用户拍板。
- `tenant_id` 一律来自认证主体；跨租户 ID 返回 404，不泄露存在性；所有 SQL 必须带 `tenant_id` 条件（现有 handler 已如此）。
- 审计事件：`finance.ledger.create`、`finance.entry.create`、`finance.entry.reverse`；字段含 actor、action、resource、digest、outcome、run_id、tenant_id。
- 审计写入失败必须阻止写操作。
- Agent 记账工具（`ledger_create` / `ledger_add_entry`）在 B1-05 中已定 L2（`B1-05-redline-guard-design.md`），与人工 HTTP 入口共享同一服务层与同一幂等约束。
- 新增 capability 键 `finance_ledger`（供 B2-01 导航门控），随 B2-05 页面交付一起挂到 features 快照（当前缺失，见 B2-01 G2）。

## 7. 与“成本”的边界

| 维度 | 账（本契约） | 成本（现有成本中心） |
|---|---|---|
| 数据源 | 公司真实资金流水 | `platform_usage_ledger` 等模型用量账本 |
| 金额含义 | 收入 / 支出 | token / 模型调用费用估算 |
| 表 | `platform_finance_*` | `016_tenant_quotas_cost.sql` 等 |
| 页面 | `/workspace/finance-ledger`（B2-05） | `/workspace/quality-cost`（#747） |
| 合并 | 禁止合并成一张表 | 禁止用财务流水冒充模型成本 |

若要把 AI 成本计入财务，只能通过显式、可审计的入账流水，不做双向隐式写入。

## 8. 本批次“不写实现代码”的边界

本签字只交付契约与迁移规格。以下**不在本批次**：114 迁移 SQL 文件、finance HTTP router、`finance_ledger` capability 接线、前端页面、`LEDGER_ROOT` 清理。它们由 B2-05 实现批次完成，并以第 10 节验收为准。

## 9. 签字与条件

**结论：有条件通过。** 条件：

1. 迁移 111 不动，缺口全部进 114，且 114 自带 `.sha256`、不新增重复编号。
2. 余额唯一写入方为触发器；实现方不得新增服务层加减余额。
3. `proof_file_id` 以现状（收支均必填）为准；若要放宽为“收入可空”，需先改 111 的后继迁移并给出数据回填方案，再改本文档。
4. 冲正唯一性、幂等唯一性依赖 114 的两个唯一索引；114 未落地前，`/entries` 的幂等与 `/reverse` 接口不得上线。
5. `run_id` 类型暂不改；若要改 uuid + FK，需单独迁移与停机窗口评审。

架构签字：架构师（2026-12-16）

## 10. 验收标准

1. 114 在空库、已跑 111 的库上均幂等执行成功，且有 `.sha256`；`validate_migrations.py` 不因 114 变红。
2. 建账本、记账、查流水、冲正、汇总五条链路有 API 测试；金额全程字符串 / Decimal，无浮点。
3. 并发记账 100 笔后 `current_balance` 等于逐笔求和（触发器口径），无丢失更新、无双重记账。
4. 幂等重放不重复记账；同 key 不同体返回 409；重复冲正返回 409。
5. 跨租户、无权限、凭证缺失或非 available 全部拒绝并留审计。
6. 账本余额与流水求和可对账；冲正后余额回到冲正前。
7. 现有 `ledger_create` / `ledger_add_entry` 与新 HTTP 入口走同一服务层与同一幂等约束，不保留第二套 SQL 语义。

## 11. 仍需用户拍板

1. 币种：本轮是否只支持 CNY（多币种需汇率表，超出两表范围）。
2. 凭证：维持“收支都必填”，还是收入可空。
3. 期初余额：是否允许导入历史期初；导入是否需单独审计与审批。
4. 冲正窗口：是否限 30 天。
5. 权限：`finance.write` 是否只给所有者 / 财务角色；是否需要 `finance.approve` 双人复核。
6. 账本数量：是否允许每租户多账本（当前契约允许），还是只允许 `main`。
