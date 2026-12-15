# B2-05 财务两表接口与表结构契约

> 状态：C6 契约草案（只写需求与契约，不写实现）
> 日期：2026-12-15
> 范围：`platform_finance_ledger` + `platform_finance_entries` 两张表，及其 HTTP 接口、权限、审计、幂等、迁移要求。
> 关联：[B2-01 落地页契约](../frontend/B2-01-landing-page-contract.md)、[D-07 财务范围](D-04-D-05-D-07-contracts.md)

## 0. 结论与现状缺口

契约采用两表单式记账：**账本表 + 流水表**，不引入第三张余额表，不做复式会计。

现状缺口（必须在 B2-05 实现时补齐）：

1. 代码已在读写 `platform_finance_ledger` / `platform_finance_entries`（`agent_platform/tools/registry_tools.py:591-711`、`734-885`），但**仓库没有任何建表迁移**；`agent_platform/storage/postgres/` 中搜不到这两张表的 `CREATE TABLE`。
2. 代码注释声称“触发器自动更新 balance”（`registry_tools.py:695`），但仓库没有该触发器迁移；当前余额更新语义不可依赖。
3. `LEDGER_ROOT = "/Users/longyi/FDE工程/finance"`（`registry_tools.py:562`）仍保留 mac 硬编码路径；虽然 handler 已转向数据库，但路径常量与注释是残留，B2-05 应删除或改配置。
4. 迁移目录当前校验基线不干净：`python3 scripts/validate_migrations.py --directory agent_platform/storage/postgres` 返回 `valid: false`，135 个 SQL、0 个 checksum sidecar，并存在重复编号（如 104、11、21、25、37）。B2-05 新迁移必须自带 `.sha256`，但不要在本批次顺手修全部历史迁移。

## 1. 两张表

### 1.1 `platform_finance_ledger`（账本）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `tenant_id` | text | PK 一部分，FK `platform_tenants` | 租户隔离 |
| `ledger_id` | text | PK 一部分，`^[a-z0-9][a-z0-9_-]{0,63}$` | 账本短标识，默认 `main` |
| `ledger_name` | text | 非空，1～128 | 展示名 |
| `currency` | char(3) | 非空，默认 `CNY`，ISO-4217 大写 | 本轮仅支持单币种账本 |
| `opening_date` | date | 非空 | 账本启用日 |
| `opening_balance` | numeric(18,2) | 非空，默认 0 | 期初余额 |
| `current_balance` | numeric(18,2) | 非空，默认 0 | 当前余额，由服务层事务维护 |
| `created_at` / `updated_at` | timestamptz | 非空，默认 now() | 审计时间 |

主键：`(tenant_id, ledger_id)`。

### 1.2 `platform_finance_entries`（流水）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `tenant_id` | text | PK 一部分 | 租户隔离 |
| `entry_id` | uuid | PK 一部分，默认 `gen_random_uuid()` | 流水 ID |
| `ledger_id` | text | 非空，FK 到账本 | 归属账本 |
| `entry_date` | date | 非空 | 业务日期，不是创建时间 |
| `type` | text | `IN ('income','expense')` | 收入/支出 |
| `amount` | numeric(18,2) | `> 0` | 金额，永远正数；方向由 `type` 决定 |
| `category` | text | 非空，1～64 | 分类，如工资/办公费/服务费 |
| `description` | text | 可空，≤ 2000 | 说明 |
| `run_id` | uuid | 可空，FK 到 `platform_runs` | Agent 记账来源 |
| `agent_id` | text | 可空 | 记账 Agent |
| `proof_file_id` | uuid | 可空，FK 到 `platform_file_assets(tenant_id, asset_id)` | 凭证文件 |
| `idempotency_key` | text | 可空，1～200 | 幂等键 |
| `reverses_entry_id` | uuid | 可空，同表自引用 | 冲正原流水 |
| `created_at` | timestamptz | 非空，默认 now() | 创建时间 |

约束与索引：

- 主键 `(tenant_id, entry_id)`。
- 外键 `(tenant_id, ledger_id) → platform_finance_ledger(tenant_id, ledger_id)`，`ON DELETE RESTRICT`。
- 外键 `(tenant_id, proof_file_id) → platform_file_assets(tenant_id, asset_id)`。
- 唯一索引 `(tenant_id, ledger_id, idempotency_key) WHERE idempotency_key IS NOT NULL`。
- 索引 `(tenant_id, ledger_id, entry_date DESC, entry_id DESC)`。
- 索引 `(tenant_id, run_id) WHERE run_id IS NOT NULL`。
- 禁止 `UPDATE`/`DELETE` 流水的普通权限；冲正通过新增一条反向流水实现（`reverses_entry_id` 指向原流水，`type` 相反，金额相同）。

### 1.3 余额不变量

```text
current_balance = opening_balance
                + sum(income.amount)
                - sum(expense.amount)
```

要求：

- 写入流水与更新 `current_balance` 必须在**同一事务**内完成。
- 对账本行使用 `SELECT ... FOR UPDATE`（或等价的串行化手段），避免并发丢失更新。
- 可选数据库触发器，但服务层必须知道自己是否依赖触发器；**不得双重记账**。建议本轮用服务层事务，不新增触发器。
- 不允许通过 API 直接改 `current_balance`；只允许通过流水变动。
- 冲正流水也参与余额计算；不允许删除原流水。

## 2. 迁移契约

新增迁移文件：`agent_platform/storage/postgres/111_finance_ledger.sql`，并附 `111_finance_ledger.sql.sha256`（64 位十六进制，内容为 SQL 文件 SHA-256）。

迁移要求：

- `BEGIN; ... COMMIT;`，全部 `CREATE TABLE IF NOT EXISTS` / `CREATE INDEX IF NOT EXISTS`，可重复执行。
- 不修改历史迁移；不制造新的重复编号。
- 若 `platform_finance_ledger` 已存在于某些环境但无迁移，迁移必须幂等补建，不删数据。
- 表名保持单数 `platform_finance_ledger`，与现有代码一致；不要改名为复数，避免 B1-05 工具重写。
- 迁移校验脚本当前基线为 `valid: false`，B2-05 只保证新迁移自身合法，并在交付说明中标注历史基线问题。

参考 DDL（契约级，不是实现）：

```sql
CREATE TABLE IF NOT EXISTS platform_finance_ledger (
    tenant_id        text NOT NULL REFERENCES platform_tenants(tenant_id) ON DELETE CASCADE,
    ledger_id        text NOT NULL CHECK (ledger_id ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
    ledger_name      text NOT NULL CHECK (length(btrim(ledger_name)) BETWEEN 1 AND 128),
    currency         char(3) NOT NULL DEFAULT 'CNY' CHECK (currency ~ '^[A-Z]{3}$'),
    opening_date     date NOT NULL,
    opening_balance  numeric(18,2) NOT NULL DEFAULT 0,
    current_balance  numeric(18,2) NOT NULL DEFAULT 0,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, ledger_id)
);

CREATE TABLE IF NOT EXISTS platform_finance_entries (
    tenant_id         text NOT NULL,
    entry_id          uuid NOT NULL DEFAULT gen_random_uuid(),
    ledger_id         text NOT NULL,
    entry_date        date NOT NULL,
    type              text NOT NULL CHECK (type IN ('income','expense')),
    amount            numeric(18,2) NOT NULL CHECK (amount > 0),
    category          text NOT NULL CHECK (length(btrim(category)) BETWEEN 1 AND 64),
    description       text CHECK (description IS NULL OR length(description) <= 2000),
    run_id            uuid,
    agent_id          text,
    proof_file_id     uuid,
    idempotency_key   text CHECK (idempotency_key IS NULL OR length(idempotency_key) BETWEEN 1 AND 200),
    reverses_entry_id uuid,
    created_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, entry_id),
    FOREIGN KEY (tenant_id, ledger_id)
        REFERENCES platform_finance_ledger(tenant_id, ledger_id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, run_id)
        REFERENCES platform_runs(tenant_id, run_id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, proof_file_id)
        REFERENCES platform_file_assets(tenant_id, asset_id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, reverses_entry_id)
        REFERENCES platform_finance_entries(tenant_id, entry_id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_finance_entries_idempotency
    ON platform_finance_entries (tenant_id, ledger_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_finance_entries_timeline
    ON platform_finance_entries (tenant_id, ledger_id, entry_date DESC, entry_id DESC);
CREATE INDEX IF NOT EXISTS idx_finance_entries_run
    ON platform_finance_entries (tenant_id, run_id)
    WHERE run_id IS NOT NULL;
```

## 3. HTTP 接口契约

统一前缀：`/api/platform/v1`；身份取认证主体，不接受客户端传 `tenant_id`。

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/finance/ledgers` | `finance.read` | 列账本 |
| POST | `/finance/ledgers` | `finance.write` | 建账本，幂等 |
| GET | `/finance/ledgers/{ledger_id}` | `finance.read` | 账本详情与余额 |
| GET | `/finance/ledgers/{ledger_id}/entries` | `finance.read` | 流水分页 |
| POST | `/finance/ledgers/{ledger_id}/entries` | `finance.write` | 人工记账 |
| POST | `/finance/ledgers/{ledger_id}/entries/{entry_id}/reverse` | `finance.write` | 冲正 |
| GET | `/finance/summary` | `finance.read` | 汇总报表 |

### 3.1 建账本

`POST /finance/ledgers`

```json
{
  "ledger_id": "main",
  "ledger_name": "工作室主账",
  "currency": "CNY",
  "opening_date": "2026-12-01",
  "opening_balance": "0.00"
}
```

响应 201：

```json
{
  "ledger_id": "main",
  "ledger_name": "工作室主账",
  "currency": "CNY",
  "opening_date": "2026-12-01",
  "opening_balance": "0.00",
  "current_balance": "0.00"
}
```

- 已存在同 `(tenant_id, ledger_id)`：200，返回现有账本，不覆盖余额（与 `ledger_create` 语义一致）。
- `ledger_id` 非法、币种非 3 位大写、期初余额非数字：422。
- 金额一律用字符串传输，禁止 JSON number，避免浮点误差。

### 3.2 记一笔

`POST /finance/ledgers/{ledger_id}/entries`

请求头：`Idempotency-Key: <1..200 字符>`（必填；也可放 body `idempotency_key`，二选一，冲突时 400）。

```json
{
  "entry_date": "2026-12-15",
  "type": "expense",
  "amount": "1280.00",
  "category": "办公费",
  "description": "显示器",
  "proof_file_id": "uuid"
}
```

响应 201：

```json
{
  "entry_id": "uuid",
  "ledger_id": "main",
  "entry_date": "2026-12-15",
  "type": "expense",
  "amount": "1280.00",
  "category": "办公费",
  "balance_after": "8720.00",
  "proof_file_id": "uuid",
  "idempotent_replay": false
}
```

规则：

- 账本必须存在；不存在返回 404，不隐式创建。
- `proof_file_id`：Agent 记账必填；人工记账建议必填。本轮契约要求**支出必须提供凭证**，收入可空；是否放宽需用户拍板（见第 6 节）。
- 凭证必须属于当前租户且 `status='available'`；否则 422。
- 相同 `Idempotency-Key` 重放：返回原 `entry_id` 与 `idempotent_replay: true`，不重复加余额；若请求体不同，返回 409。
- 余额并发更新使用事务与行锁；失败整体回滚，不产生半条流水。

### 3.3 查流水

`GET /finance/ledgers/{ledger_id}/entries?from=&to=&type=&category=&limit=&cursor=`

- `from`/`to` 为 ISO date，闭区间；`type` 为 `income|expense`；`limit` 1～200，默认 50。
- `cursor` 为稳定游标（`entry_date + entry_id`），不接受 offset。
- 响应：

```json
{
  "items": [
    {
      "entry_id": "uuid",
      "entry_date": "2026-12-15",
      "type": "expense",
      "amount": "1280.00",
      "category": "办公费",
      "description": "显示器",
      "proof_file_id": "uuid",
      "proof_filename": "receipt.pdf",
      "run_id": null,
      "agent_id": null,
      "reverses_entry_id": null,
      "created_at": "2026-12-15T10:00:00+00:00"
    }
  ],
  "next_cursor": null
}
```

### 3.4 冲正

`POST /finance/ledgers/{ledger_id}/entries/{entry_id}/reverse`

```json
{ "reason": "重复记账", "entry_date": "2026-12-16" }
```

- 生成一条反向流水，`reverses_entry_id` 指向原流水，金额相同、方向相反。
- 原流水不可删除、不可修改。
- 同一条流水只能冲正一次；重复冲正返回 409。

### 3.5 汇总

`GET /finance/summary?from=&to=&ledger_id=`

```json
{
  "currency": "CNY",
  "opening_balance": "0.00",
  "income": "20000.00",
  "expense": "11280.00",
  "net": "8720.00",
  "current_balance": "8720.00",
  "by_category": [
    { "category": "服务费", "type": "income", "amount": "20000.00" },
    { "category": "办公费", "type": "expense", "amount": "1280.00" }
  ]
}
```

- 汇总必须与流水逐笔可核对；`net = income - expense`。
- 不允许用 0 代替缺失金额；无数据时返回 0 与空数组，并明确 `range`。
- 成本（模型 token 费用）不在本接口；见第 5 节边界。

## 4. 权限、审计与租户隔离

- 权限键：`finance.read`（查看）、`finance.write`（记账/冲正/建账）。是否新增更细的 `finance.approve` 由用户拍板。
- 所有查询/写入强制 `tenant_id` 来自认证主体；跨租户 ID 返回 404，不泄露存在性。
- 审计事件：`finance.ledger.create`、`finance.entry.create`、`finance.entry.reverse`；字段含 actor、action、resource、digest、outcome、run_id、tenant_id。
- 审计写入失败必须阻止写操作。
- Agent 记账工具（`ledger_create`/`ledger_add_entry`）走 B1-04 的 L2 审批，不直接复用人工 HTTP 权限；两条入口共享同一服务层与同一幂等约束。

## 5. 与“成本”的边界

| 维度 | 账（本契约） | 成本（现有成本中心） |
|---|---|---|
| 数据源 | 公司真实资金流水 | `platform_usage_ledger` 等模型用量账本 |
| 金额含义 | 收入/支出 | token/模型调用费用估算 |
| 表 | `platform_finance_ledger` + `platform_finance_entries` | 现有用量/配额表（`016_tenant_quotas_cost.sql`） |
| 页面 | `/workspace/finance-ledger`（B2-05） | `/workspace/quality-cost`（#747） |
| 合并 | 禁止合并为一张表 | 禁止用财务流水冒充模型成本 |

如未来需要“AI 成本计入财务”，只能通过一条显式、可审计的转账/入账流水，不得让两个账本互相隐式写入。

## 6. 需用户拍板的点

1. 币种：本轮是否只支持 CNY？多币种需要汇率表，超出两表范围。
2. 凭证：支出是否强制 `proof_file_id`？收入是否也需要？
3. 期初余额：是否允许导入历史期初？导入是否需要单独的审计与审批。
4. 冲正窗口：是否允许无限期冲正，还是限定 30 天。
5. 权限：`finance.write` 是否只给所有者/财务角色；是否需要 `finance.approve` 双人复核。
6. 账本数量：是否允许每个租户多个账本（本契约允许），还是只允许 `main`。

## 7. 验收标准

1. 新迁移可在空库与已有库幂等执行，且有 `.sha256`。
2. 建账本、记账、查流水、冲正、汇总五条链路有 API 测试；金额全程字符串/Decimal，无浮点。
3. 并发记账 100 笔后余额等于逐笔求和；无丢失更新。
4. 幂等重放不重复记账；不同请求复用同一 key 返回 409。
5. 跨租户、无权限、缺失凭证全部拒绝并审计。
6. 账本余额与流水求和可对账；冲正后余额回到冲正前。
7. 现有 `ledger_create`/`ledger_add_entry` 工具改为走同一服务层，不保留第二套 SQL 语义。
