# 一句话派活：最小接线方案（设计稿）

> 状态：只做设计，不改代码、不提交。所有结论以本仓库当前代码为准，行号为当前工作区版本。
> 目标：让平台从「能跑」变成「一条能走完的路」——一句话进来，公司接住，排日程 / 算成本 / 记账 / 操作电脑分别落到可追踪的动作上。

---

## 0. 结论先行

1. **派活层新建 `agent_platform/dispatch/`，做控制平面，不塞进 `workflows/` 或 `runtime/`。**
   `workflows/` 是单 Run 内的 DAG 编译与多专家编排，`runtime/` 是执行期；派活要跨 Agent 创建多个任务/Run，属于控制平面，只能复用它们的端口，不能住在里面。
2. **四个能力不是四个新平台，而是四组「已有账本 + 一个新表/一组新工具」。**
   日程要新建 `platform_agenda_items`；成本直接读现有配额账本；记账要补上缺失的 `platform_finance_*` 迁移；操作电脑不自研，接外部电脑工具作为受管工具，前提是先把 `local_runtime` 接回 `SupervisedToolGateway`。
3. **未挂载模块里，真正「接线即用」的只有 `notifications.py`；`search.py` 小改可用；`value_management.py` 可接但不是本周重点；数字员工、市场、知识资产等多数是壳，别碰。**
4. **最薄的一刀 = 1 个迁移 + `dispatch` 包 + 1 个种子脚本 + 1 处 Gateway 接线 + 改造现有「指令中心」页面。**
   不改 Workflow、不改黑板、不改知识库、不改 3D 办公室、不做复式记账。
5. **沙箱内只能做静态核对与带假端口的单测。**
   端到端必须落到有 PostgreSQL 16 / Redis / MinIO 的机器上；本环境没有 docker、也没有平台依赖，无法在这里证明「任务真的被 worker 执行」。

---

## 1. 一句话派活落在哪

### 1.1 先看现状：入口和执行是两条各自为政的线

| 事实 | 证据 |
|---|---|
| 真正被使用的执行图只有 `deploy/local_runtime.py`：单节点 `assistant`，模型回复 + 最多 5 轮工具调用 | `deploy/local_runtime.py:641-914` |
| 工具调用**绕过** `SupervisedToolGateway`，直接拿 `REGISTRY_TOOL_HANDLERS` 调 handler | `deploy/local_runtime.py:853-864`；handler 注册表 `agent_platform/tools/registry_tools.py:1120-1242` |
| `agent_platform/runtime/` 共 8901 行，但执行图只用到其中少数组装件（`production_composition`、`workbench_tasks`、`langgraph_adapter` 等），其余是平行实现 | `find agent_platform/runtime -name '*.py' | xargs wc -l` = 8901；调用点 `deploy/local_runtime.py:43-57`、`999-1009` |
| 平台已经有一个「跨 Agent 派活」工具 `task_dispatch`，但它写的是遗留 `platform_tasks` 表 | `agent_platform/tools/registry_tools.py:214-545`；插入 `373-408` |
| 网页入口「指令中心」目前是**手动选 Agent**，代码里明确写着「自动分配策略尚未接入」 | `frontend/src/features/quickstart/QuickStartPage.tsx:197-243`，第 240 行 |
| 飞书入口已经会做关键词/描述匹配，但它绕过了统一派活层，直接 `POST /workbench/tasks` | `agent_platform/feishu/listener.py:229-315`、`417-432` |

结论：平台不是没有「单点能力」，而是缺**一个统一的控制平面入口**。现在的入口各自决定「派给谁」，规则散在飞书关键词和网页下拉框里，所以每加一个 Agent 都要重新教一遍。

### 1.2 为什么不是 `workflows` / `runtime`

- `workflows/` 的输入是**已经声明好的工作流版本**，由 `definition_compiler` 编译、由 Run 执行器在**一个 Run 内**跑 DAG；`multi_expert` 的专家协作也发生在同一个 Run/黑板内（`agent_platform/workflows/multi_expert.py:1-50`）。它不负责「根据一句话创建 3 个不同 Agent 的任务」。
- `runtime/` 的职责是单次 Run 的执行、生命周期、检查点；把自然语言入口放进去，等于把 HTTP/控制平面逻辑塞进执行期，还会继续扩大那 8901 行平行实现。
- `api/` 只做 HTTP 适配，不承载编排。

### 1.3 新模块位置与职责边界

建议新增：

```
agent_platform/dispatch/
  __init__.py
  models.py        # DispatchRequest / DispatchPlan / PlanStep / DispatchView
  routing.py       # 角色解析：capability -> registry agent_id（纯函数，可单测）
  planner.py       # 一句话 -> 计划：一次结构化模型调用 + 规则兜底
  service.py       # 计划确认、分步执行、状态推进、幂等
  postgres.py      # platform_dispatches / platform_dispatch_steps / platform_agenda_items 仓储
  api.py           # create_dispatch_router()
```

**它负责**：
- 接收一句话，产出可审阅的计划（步骤、目标角色、能力类型、期望产出、风险级别）。
- 把计划落库，按步骤调用不同的**端口**：任务中心、日程仓储、财务仓储、审批服务、外部电脑工具适配器。
- 跟踪每一步的状态，给前端/飞书返回统一的 `dispatch_id` 和深链。

**它不负责**：
- 不执行 Run、不调用模型、不直接碰 `platform_runs`（通过任务中心端口）。
- 不实现审批决策（通过 `ApprovalService`）。
- 不做配额计量（复用 `QuotaService` / `platform_usage_ledger`）。
- 不替代 `task_dispatch` 工具；Agent 在执行中互相转派仍走 Run 内的委托机制。

**依赖方向**：`dispatch -> control_plane（注册表）/ runtime.task_service（端口）/ approval / quotas（只读）/ scheduling（日程）`，绝不 `dispatch -> deploy.local_runtime`。

**关于 Run 内转派**：仓库里其实已经有一套更干净的「子 Run 委托」实现——`runtime/delegation.py:127` 的 `SupervisedDelegationService`（深度/环检测/工具白名单）和 `runtime/delegation_task_center.py:23` 的 `TaskCenterChildRunExecutor`（落盘子 Run、复用 worker）。它们目前**在生产中没有调用点**，而 `task_dispatch` 工具反而绕开它们直接写 `platform_tasks`。本期不强行接这套（需要 tenant-bound `ExpertRegistry` 适配器），但明确：不要再复制第三套转派逻辑，后续把 `task_dispatch` 收敛到这套受控委托上。

### 1.4 链路上每一段由谁负责

| 链路段 | 负责者 | 具体落点 | 明确不负责 |
|---|---|---|---|
| 入口 | Web「指令中心」+ 飞书 listener | `QuickStartPage.tsx` 改成一句话输入；`feishu/listener.py:_run` 改调 `/dispatch` | 不在入口做角色判断 |
| 任务拆解 | `dispatch/planner.py` | 一次模型调用，输出严格 JSON：`steps[] = {capability, objective, deliverable, due_at?, risk}`；最多 3 步；失败回落规则模板 | 不让模型直接指定 `agent_id`，也不让模型决定风险等级 |
| 角色解析 | `dispatch/routing.py` | 从注册表读 `definition.capabilities` + `description`，把 `capability` 映射到唯一 `agent_id`；歧义则返回候选让人选 | 不维护第二份 Agent 名单 |
| 分派 | `dispatch/service.py` | 任务类步骤调任务中心 `submit_task`；日程类写 `platform_agenda_items`；财务类写 `platform_finance_entries`；电脑类生成审批 | 不自己造 Run、不自己写 `platform_tasks` |
| 执行 | 现有执行图 | `deploy/local_runtime.py` + 任务 worker（`runtime/workbench_tasks.py:379-540`） | 不改执行图结构 |
| 跟踪 | `dispatch` 两张表 + 任务中心 | `platform_dispatches` / `platform_dispatch_steps`，步骤里存 `task_id`/`run_id`/`approval_id` | 不复制 Run 状态机 |
| 提醒 | 现有调度器 | `scheduling/service.py` 新增一个 `agenda_reminder` 作业；复用 `platform_notification_log` 去重和 `FeishuNotifier` | 不新建第二套调度 |
| 成本/记账 | 配额账本 + 财务账本 | 成本读 `platform_usage_ledger`；记账写 `platform_finance_entries` | 不让 dispatch 直接改余额 |

### 1.5 载体：两张新表 + 状态机

`platform_dispatches`（一次派活）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `tenant_id` | text | 必带，所有查询的第一谓词 |
| `dispatch_id` | uuid | 主键 |
| `actor_id` | text | 发起人 |
| `raw_text` | text | 用户原话，永久保留，便于复盘「它为什么这么理解」 |
| `status` | text | `received / planned / confirmed / dispatched / partial / succeeded / failed / cancelled` |
| `plan` | jsonb | 模型原始计划 + 规则兜底的版本号，审计用 |
| `session_id` | uuid | 可空，关联对话 |
| `project_id` | text | 可空，成本/日程归属 |
| `idempotency_key` | text | `tenant_id + actor_id + key` 唯一 |
| `created_at / updated_at / finished_at` | timestamptz | |

`platform_dispatch_steps`（计划中的一步）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `tenant_id` / `dispatch_id` | text / uuid | 联合主键的一部分 |
| `step_no` | int | 顺序 |
| `capability` | text | `task / agenda / finance / cost / desktop / answer` |
| `agent_id` | text | 解析后的执行角色，可空（纯平台动作） |
| `objective` | text | 这一步要做什么 |
| `input` | jsonb | 传给任务/工具的结构化参数 |
| `status` | text | `pending / running / waiting_approval / succeeded / failed / skipped` |
| `task_id` / `run_id` | uuid | 任务类步骤的产物 |
| `agenda_item_id` | uuid | 日程类步骤的产物 |
| `finance_entry_id` | uuid | 记账类步骤的产物 |
| `approval_id` | uuid | 高风险步骤的审批 |
| `result` / `last_error` | jsonb / text | |

**为什么不复用 `platform_tasks`**：工作台任务已经是 Run 原生（`platform_runs.task_id = run_id`，见 `runtime/postgres_lifecycle.py:59-69`），`platform_tasks` 只被遗留 `task_dispatch` 使用；而且 `platform_tasks.agent_id` 还有到 `platform_agents` 的外键（`storage/postgres/028_task_center_interventions.sql:27`），registry 原生 Agent 不一定有影子行。新表只做「计划/步骤」，任务本身仍交给任务中心。

### 1.6 最小接口

```
POST /api/platform/v1/dispatch
  body: {text, project_id?, session_id?, idempotency_key?}
  202 -> {dispatch_id, status, plan: {steps:[...]}, requires_confirmation: bool}

GET  /api/platform/v1/dispatch/{dispatch_id}
  -> {dispatch, steps:[{...task_id/run_id/agenda_item_id/approval_id}]}

POST /api/platform/v1/dispatch/{dispatch_id}/confirm
  仅对 requires_confirmation=true 的计划执行

POST /api/platform/v1/dispatch/{dispatch_id}/steps/{step_no}/retry
```

**两段式**是刻意的：一句话不应默认执行高风险动作。`L0/L1` 步骤可直接执行；`L2` 步骤生成审批；`L3` 步骤直接标记 `skipped` 并提示「需你本人操作」。

---

## 2. 四个能力分别怎么落

### 2.1 排日程：新建表，不要复用定时作业表

**现状**：`platform_scheduled_jobs` 是系统级周期作业（`job_id + interval_seconds`，见 `storage/postgres/099_scheduled_jobs.sql:5-24`），没有「对象、开始时间、关闭时间、提醒节点、关闭证据」这些日程语义；`platform_tasks` 也没有 `due_at`。

**结论**：新建 `platform_agenda_items`，最小字段：

```sql
tenant_id        text   not null
item_id          uuid   not null default gen_random_uuid()
title            text   not null
detail           text   not null default ''
owner_actor_id   text   not null              -- 谁的事
agent_id         text                        -- 哪个角色在盯（可空）
start_at         timestamptz                 -- 开始
due_at           timestamptz                 -- 关闭时间
remind_offsets   int[]  not null default '{1440,120}'  -- 提前分钟数
next_remind_at   timestamptz                 -- 由触发器/服务计算，便于扫描
status           text   not null default 'planned'  -- planned/active/done/cancelled
source_dispatch_id uuid                     -- 来自哪次派活
source_run_id    uuid
evidence_asset_id uuid                      -- 关闭证据（复用 platform_file_assets）
created_by       text   not null
created_at/updated_at/closed_at timestamptz
primary key (tenant_id, item_id)
```

**提醒**：在 `scheduling/service.py:62-83` 的 `DEFAULT_JOBS` 增加 `agenda_reminder`（建议 300 秒），实现 `_job_agenda_reminder` 扫描 `next_remind_at <= now()`，写 `platform_scheduled_job_runs`，用现有 `_notify` + `platform_notification_log` 去重。这样不需要新事件队列，也不需要改调度器循环。

**角色分工**：`secretary` 角色卡本来就定义「计划与日程的唯一入口」「无证据不关」（`agents/secretary/ROLE.md:1-5`）。派活层只负责把计划写成条目；催办、关闭证据检查由 secretary 的对话/工具完成。

### 2.2 算成本：直接复用配额账本，只补归属维度

**能复用的部分**（这块是平台目前唯一真正闭环的）：
- 预留：`platform_quota_reservations.reserved_cost_usd`，在模型调用前写入（`storage/postgres/016_tenant_quotas_cost.sql:21-33`）。
- 结算：`platform_usage_ledger.cost_usd / input_tokens / output_tokens / run_id / agent_id / project_id / task_id / model_key / source`，append-only（`016...:42-66`，`042...:26-43`）。
- 代码路径：`agent_platform/models/runtime_router.py:545-592`（reserve）、`787-818`（settle）；`quotas/run_ledger.py:54-210`。
- 展示：现有 `CostQualityCenter` 已经消费 `/platform/v1/quotas/usage/summary` 与 `/usage`（`frontend/src/features/quality-cost/CostQualityCenter.tsx:212-219`）。

**因此「算成本」不需要新账本**：按 `run_id`/`agent_id`/`project_id` 聚合 `platform_usage_ledger` 即可，预估用预留额、实际用结算额。派活步骤里存 `task_id`，就能把一次派活的成本归集起来。

**还差的维度**：
1. **币种/汇率**：价格卡只支持 USD（`quotas/pricing.py:10-24`），公司账大概率是 CNY；需要 `fx_rate + rate_date`，否则不能直接入账。
2. **非模型成本**：工具调用、存储、人工工时目前不在账本里；`platform_usage_ledger` 有 `tool_calls/storage_bytes/runtime_ms` 但没有金额。
3. **分摊规则**：项目/客户/角色维度的分摊比例没有配置；`project_id` 已有，客户维度没有。
4. **报价加价**：对外报价 = 成本 × 倍率 + 固定费，现在没有。
5. **预算 vs 实际**：`platform_quota_budgets` 有硬/软额度，但没有「按派活批预算」的概念。

**最小做法**：先做「成本查询工具」而不是新平台——新增 `cost_query` 工具（`READ_ONLY`），入参 `start/end/run_id/agent_id/project_id`，直接读配额账本返回 USD 小计与按模型/角色明细；前端在派活结果里显示「本次预估 / 已发生」。CNY 展示先按环境变量 `FINOPS_USD_CNY_RATE` 换算并明确标注「估算，未入账」。

**边界要说清**：如果你说的「算成本」是**给客户报价的成本**，现状只能算清「模型调用」这一项；人工工时、工具订阅、管理费分摊、报价倍率都不在仓库里。第一版只承诺「AI 成本算得清」，不承诺「项目全成本核算」。

### 2.3 记账：配额账本只能当「成本发生额」，不能当公司账

**现状**：`ledger_create / ledger_add_entry / ledger_query / ledger_report` 四个工具已经存在（`tools/registry_tools.py:578-886`），并且设计得不错：有 `run_id/agent_id/proof_file_id` 归属，有分类汇总，有流水。

**但它们现在跑不起来/不可交付**：
1. **表没有迁移**：全仓库没有任何 `CREATE TABLE platform_finance_ledger / platform_finance_entries`，只有 handler 里的 SQL（grep 证据：`registry_tools.py:578-886` 是唯一引用）。新机器上第一次记账必然 `UndefinedTable`。
2. **硬编码 macOS 路径**：`LEDGER_ROOT = "/Users/longyi/FDE工程/finance"`（`registry_tools.py:562`），换机即失效；虽然主路径已改成 DB，但这个常量仍会误导。
3. **所有流水都强制凭证**：`proof_file_id` 必填（`registry_tools.py:665-669`），系统自动产生的 AI 成本流水没有凭证，永远记不进去。
4. **没有币种/汇率/往来对象/科目**：`platform_finance_entries` 设计里只有 `type/amount/category/description`，不足以对账。

**结论**：可以**把配额账本当作「AI 成本发生额」的唯一来源**，但不能把它当记账基础。记账需要自己的账本 + 流水表，且要补维度：

| 维度 | 现状 | 最小补齐 |
|---|---|---|
| 币种/汇率 | 无 | `currency`, `fx_rate`, `amount_base` |
| 科目 | 只有 `category` 文本 | `account_code`（先枚举：模型成本/工具成本/人力/办公/服务收入） |
| 往来对象 | 无 | `counterparty`（客户/供应商） |
| 凭证 | 必填 `proof_file_id` | 手工流水必填；`source='system_usage'` 可空 |
| 幂等 | 无 | `source_ref` 唯一（如 `usage_event_id`），防止重复入账 |
| 期间/结账 | 无 | `period`（YYYY-MM），先不做结账锁定 |
| 借贷 | 单式（收入/支出） | 第一版保持单式，明确「不是复式会计」 |
| 冲销 | 无 | 不做反向分录，先只允许新增；错账用 `reversal_of` 预留列 |

**最小做法**：
- 迁移里创建 `platform_finance_ledger` + `platform_finance_entries`，字段按上表补。
- 把 `registry_tools.py` 的四个 handler 改成调用一个 `finance` 仓储（同文件内函数或新 `agent_platform/finance/ledger.py`），不再内联 SQL、不再用文件路径。
- 增加一个系统入口：run 结算后（或定时作业）把 `platform_usage_ledger` 中未入账的 `event_id` 写成 `expense / account_code=model_cost / source=system_usage / source_ref=event_id`，金额按配置汇率换算；没有汇率就只记 USD 原币，不猜。
- 手工记账仍由 finance agent 通过 `ledger_add_entry` 完成，保留凭证要求。

### 2.4 操作电脑：不自研「手」，只造「缰绳」——外部工具作为受管工具接入

**定位**：平台不实现截屏、点击、输入，也不内嵌 OpenClaw。外部电脑操作工具（OpenClaw 或同类）作为**受管工具后端**接入；平台只负责五件事：注册、风险、审批、审计、幂等与降级。外部工具的行为边界、系统权限、安装升级由它自己负责。

**现状核对**：`grep -rn "computer|pyautogui|xdotool|screenshot|playwright" agent_platform` 没有找到任何桌面操作实现；`agent_platform/sandbox/` 只有 OCI 生命周期（`sandbox/oci.py`），不是桌面。所以接入点是新建的，但「手」在外部。

#### 2.4.1 选型：CLI/进程适配，不直连 MCP

**选最省事的：进程 + stdin/stdout JSON。**

- 仓库里没有通用 outbound MCP client；`runtime/strands_mcp_provider.py` 是可选依赖，且面向「平台自己的 Gateway MCP」而不是任意外部桌面工具，直接接 MCP 还要处理 session、鉴权、重连、工具发现。
- 外部桌面工具通常自带 CLI（或能通过 `uvx`/`npx` 启动）。进程适配最容易做：固定可执行文件、固定参数、硬超时、杀进程组、限制环境变量，**不经过 shell**。
- 如果外部工具只提供 MCP，用一个独立的 `mcp-proxy` 进程把它包成 CLI（不在本仓库实现、不归平台维护）；平台仍然只对接 CLI，不引入 MCP 客户端。
- 配置（环境变量，不新增配置文件）：
  - `DESKTOP_TOOL_CMD=/absolute/path/to/openclaw`（必须是绝对路径，禁止 `sh -c`）
  - `DESKTOP_TOOL_TIMEOUT_SECONDS=30`
  - `DESKTOP_TOOL_PROFILE=default`（透传给外部工具的 profile/账号名）

**调用协议**（平台 <-> 外部工具）：

```json
// stdin
{"action":"observe|open|input|command","arguments":{...},"idempotency_key":"tenant:run:call"}

// stdout
{"status":"succeeded|failed","output":{...},"error":{"code":"...","message":"..."}}
```

平台只读 stdout 的 JSON，限制输出大小（默认 1 MiB）；stderr 只保留尾部 500 字符并脱敏。外部工具负责把截图落到临时文件并返回 `{"artifact_path": "..."}`；适配器再通过现有文件资产端口登记，避免把大图塞进模型上下文。

#### 2.4.2 注册：一个适配文件 + 四个固定工具

新增 `agent_platform/tools/external_desktop.py`，定义四个 `ToolDefinition` 并合并进 `REGISTRY_TOOL_HANDLERS`（`agent_platform/tools/registry_tools.py:1120-1242`）。四个定义都必须提供 `resource_resolver`、`resource_authorizer` 和 `input_schema`：`SupervisedToolGateway` 构造时会强制校验前两者，缺一个就拒绝启动（`tools/gateway.py:106-117`）；`input_schema` 在调用前由 jsonschema 校验，是第一道输入防线（`tools/gateway.py:239-249`）。

**不做动态工具发现**：外部工具新增能力时，必须新增一个经过风险评审的 `ToolDefinition`；模型不能传任意 `action` 字符串，避免「一个万能工具」把风险等级变成模型可选项。工具仍然只在 Agent 的 `tool_ids` 声明后才暴露（`deploy/local_runtime.py:673-683`）。

#### 2.4.3 风险等级：四档，按最坏后果定

| 平台 tool_id | 外部 action | RiskLevel | 策略 |
|---|---|---|---|
| `desktop_observe` | 截屏、列窗口、读前台应用 | `READ_ONLY`（L0） | 自动执行，写 `platform_tool_audit` |
| `desktop_open` | 打开 App/URL、切换窗口、滚动 | `INTERNAL_REVERSIBLE`（L1） | 自动执行，写审计 |
| `desktop_input` | 点击、输入文本、按键、粘贴 | `EXTERNAL_OR_IRREVERSIBLE`（L2） | 调用前必须有人工审批；审批绑定完整动作摘要 |
| `desktop_command` | 执行命令/脚本、删文件、登录、支付 | `FINANCIAL_OR_SECURITY`（L3） | Agent 永远不可执行；只允许人在控制台直接操作 |

对应 `RiskLevel` 见 `agent_platform/approval/policy.py:16-20`：L2 需要 `approval_id` 且 `approved_action_hash == request.digest()`（`policy.py:80-88`）；L3 直接拒绝（`policy.py:74-78`）。

`desktop_command` 保留注册是为了让模型看到明确边界并留下 `denied` 审计，不是给 Agent 留后门；它没有可用的 Agent 执行路径。

#### 2.4.4 审批必须卡在调用之前

1. 模型调用 `desktop_input` → `SupervisedToolGateway.call` 先做 `resource_resolver`，资源由服务端从参数推导（`desktop:screen` / `desktop:<app_id>` / `desktop:command`），**不接受模型自报**。
2. 构造 `ActionRequest(action=tool_name, resource=resolved, parameters=normalized_args, actor_id, approval_id)`，在 handler/子进程启动**之前**执行 `SupervisedPolicy.evaluate`（`tools/gateway.py:313-339`）。没有审批就直接 `ToolExecutionDenied("valid human approval is required")`，外部工具进程根本不会启动。
3. 运行层捕获这个拒绝，调用 `ApprovalService.request(...)` 写 `platform_approvals`（表在 `storage/postgres/001_platform_core.sql:107-125`，`risk_level` 只允许 2..3），把 `approval_id` 挂到当前 Run 的待决策项上。
4. 前端在现有审批中心 `/operations/approvals` 批准；`PostgresApprovalVerifier.consume`（`approval/postgres.py:13-40`）校验 digest、run、policy_version 并一次性消费。
5. 批准后带 `approval_id` 重试同一工具调用；`approval_id` 由运行层从步骤/干预记录读取，**不由模型传入**。`PostgresToolEffectStore` 保证不会重复点击/重复输入。L3 不进入审批，直接返回「需你本人操作」，派活步骤标记 `skipped`。

#### 2.4.5 action_digest 怎么算

完全复用现有策略的摘要，不另造一套（`approval/policy.py:31-45`）：

```python
canonical = json.dumps(
    {"action": tool_name, "resource": resolved_resource,
     "actor_id": actor_id, "parameters": normalized_args},
    ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
)
digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
```

关键约束：

- `parameters` 必须是**归一化后的外部动作参数**（补默认值、去未知键、统一类型），审批时和重试时用同一个归一化函数；否则 digest 必然不匹配。
- `parameters` 里不要把 `approval_id`、时间戳、trace id 这类易变字段算进去；截图/窗口句柄等运行时值由服务端在调用前固定并写进参数，不能由外部工具回填后再算 digest。
- `resource` 必须由 `resource_resolver` 从参数确定性推导，例如 `desktop:<bundle_id>` 或 `desktop:screen`；路径类资源要 `realpath` 规范化。
- 如果外部工具会改写参数（例如自动补全坐标），在**调用前**完成归一化，调用后不再重算 digest。

#### 2.4.6 幂等：平台兜底，外部工具可选配合

- Gateway 对 L2/L3 强制要求幂等存储、`run_id`、`call_id`（`tools/gateway.py:282-311`）；缺任何一项直接拒绝。
- `call_id` 由运行层为每个逻辑工具调用生成一次，重试同一逻辑调用时复用；`PostgresToolEffectStore`（`tools/idempotency.py:135`）在子进程启动前 `claim`，成功后 `complete`，失败 `fail`。
- 相同 `(tenant_id, run_id, call_id)` + 相同 digest → 返回已存结果（`replayed`）；digest 不同 → 拒绝；状态不是 `retryable` → 拒绝并要求对账。
- 同时把 `idempotency_key = "tenant:run:call"` 透传给外部 CLI（若它支持）；外部工具不支持时，以平台 effect store 为准，语义是 **at-most-once**，绝不自动重试。
- 超时发生在子进程启动之后 = 副作用未知：标记 `failed`，进入现有 Run 页的 tool-effect 对账（`/operations/runs/:runId`），不自动重试。

#### 2.4.7 失败与超时怎么回报

| 情况 | 适配器返回 code | 处理 |
|---|---|---|
| 可执行文件不存在/不可执行/版本不兼容 | `unavailable` | 不启动；返回结构化错误；派活步骤 `skipped` |
| 启动后超过 `DESKTOP_TOOL_TIMEOUT_SECONDS` | `timeout` | 杀进程组；effect 标记 failed；需对账，不重试 |
| 非零退出 | `tool_error` | 带 stderr 尾部（脱敏）；effect failed；返回给模型 |
| stdout 不是合法 JSON / 超过大小限制 | `invalid_output` | 视为失败；不信任输出内容 |
| 策略/授权拒绝 | `denied` | Gateway 直接抛 `ToolExecutionDenied`；不启动进程 |

统一返回给模型的结构是 `{"status":"failed","code":"...","message":"..."}`，同时写 `platform_tool_audit`（`outcome=failed/denied`）。派活步骤记 `failed` 并保留错误，不把技术栈信息直接抛给用户。

#### 2.4.8 外部工具不可用时怎么降级

- 适配器内置 `probe()` 健康探针（不注册成 LLM 工具）：执行 `<cmd> --version` 或一次 3 秒的 `observe`，缓存 30 秒；派活前和 Run 启动时各探一次。
- 不可用时的行为：
  - **L2 步骤先 `probe()` 再申请审批**，避免让人批准一个注定失败的操作；
  - 工具仍然注册，但调用直接返回 `{"status":"unavailable","message":"外部电脑工具未安装或未启动，已跳过电脑步骤"}`；
  - `dispatch` 把 desktop 步骤标记 `skipped`，其余步骤照常执行，结果页给出可操作提示（安装/启动哪个命令）；
  - **绝不回退到平台自研自动化、`shell=True` 或任意脚本**。
- 如果外部工具只支持部分动作，`probe()` 返回 `supported_actions`；不支持的子能力对应工具返回 `unavailable`，planner 不生成该步骤。
- 平台不负责静默安装或升级外部工具；版本不兼容就显式失败。

#### 2.4.9 前置条件（否则审批只是纸面）

- **必须先把 `deploy/local_runtime.py` 接回 `SupervisedToolGateway`**：`deploy/local_runtime.py:853-864` 现在直接调 handler，审批和执行期策略完全不生效。
- 在 `build_run_execution` 注入：
  - `approval_verifier = PostgresApprovalVerifier(connection_factory)`
  - `audit_sink = PostgresAuditSink(connection_factory)`
  - `idempotency_store = PostgresToolEffectStore(connection_factory)`
  - 每次工具调用生成 `call_id`（uuid），传 `run_id/agent_id/actor_roles=("*",)`；`actor_id` 取 Run 的 `created_by`（发起人），不是 Agent id，这样审批摘要把人绑定住。
- 依赖表已存在：`platform_tool_audit`（`001_platform_core.sql:147`）、`platform_tool_effects`（`013_tool_effect_idempotency.sql`）、`platform_approvals`（`001_platform_core.sql:107`）。
- `ops` 等角色的 `tool_ids` 要显式包含 `desktop_*`，否则 `tool_schemas_for_llm` 不会暴露（`deploy/local_runtime.py:673-683`）。
- 外部工具以独立进程运行，平台只给它最小环境变量和白名单参数；不把平台数据库 DSN、密钥传给它。

### 2.5 一句话派活：载体是「计划 + 步骤」，不是一张任务表

一句话派活的本质是**一次请求可能产生多种产物**：一个日程、一笔账、一次电脑操作、若干个 Agent 任务。`platform_tasks` 是一对一（一个 Agent 一个 input），`platform_runs` 是执行记录，都装不下「计划」。所以用 `platform_dispatches + platform_dispatch_steps` 作为载体，步骤再分别指向任务/日程/账目/审批。

这也是「不用每个 Agent 去教」的关键：
- 新 Agent 只要在注册表 `definition.capabilities` 里声明能力（例如 `["schedule","ledger"]`），派活层就能路由到它；
- 入口不再维护关键词表，飞书和网页共用同一套路由；
- 计划、审批、结果都留痕，出问题能定位是「理解错」还是「执行错」。

---

## 3. 未挂载模块：具体文件与处置

按 router 工厂统计：**13 个文件、15 个 router、49 个端点**未挂载（`digital_employees.py` 含 2 个 router）。证据：`agent_platform/api/app.py` 与 `production.py` 的 `include_router` 列表均无这些工厂；端点数为 `@router.*` 计数。

| 文件 | 用途 | 判断 | 原因 / 要改什么 |
|---|---|---|---|
| `api/notifications.py` | 待审批 + 死信的只读通知流 | **接线即用** | 只依赖 `connection_factory`，读的就是 `platform_approvals`/`platform_run_dead_letters`（`notifications.py:20-88`）。挂上后老板有统一待办。 |
| `api/search.py` | 跨实体搜索 | **小改后可用** | 只依赖 `connection_factory`，但任务分支查的是遗留 `platform_tasks`（`search.py:47-75`），工作台任务是 Run 原生，会搜不到；补一个 `platform_runs` 分支即可。 |
| `api/value_management.py` | AI 价值归因/ROI | **可接线，但不是本周重点** | `value_management_postgres.py` 仓储和 `ai_value_*` 表都在（`storage/postgres/104/105`），但它是 ROI 不是记账，别混用。 |
| `api/digital_employees.py` | 数字员工目录 + 团队模板 | **别碰** | 只有 API 协议，没有任何服务实现；仓库里搜不到 `search_employees` 的实现。接上只会 503。 |
| `api/marketplace.py` | 生态市场 | **别碰** | 只有治理骨架（`marketplace/governance.py`），没有目录/安装/签名服务；且不属于「一家公司」主线。 |
| `api/knowledge_assets.py` | 知识资产 | **要改** | 仓储只有 `InMemoryKnowledgeAssetRepository`（`knowledge/asset_lineage.py:121`），没有 Postgres 实现。 |
| `api/knowledge_catalog.py` | 知识目录 | **要改** | 同上，`KnowledgeCatalogRepository` 只有协议/内存实现（`knowledge/catalog.py:94`）。 |
| `api/knowledge_asset_governance.py` | 知识资产治理 | **要改** | 只有内存仓储（`knowledge/asset_governance.py:155`）。 |
| `api/graph_extraction.py` | 图谱抽取 | **要改** | 服务存在（`graph/knowledge_extraction.py:245`），但依赖图谱/抽取链路，不是本周必需。 |
| `api/evaluation_variants.py` | 评测变体 | **别碰** | 评测体系支线，和派活主线无关。 |
| `api/prompt_operations.py` | Prompt 运营 | **别碰** | 依赖 Prompt Registry + 评测门禁，主线不需要。 |
| `api/supply_chain.py` | 供应链准入 | **别碰** | 供应链治理支线。 |
| `api/supply_chain_governance.py` | 供应链治理 | **别碰** | 同上。 |

**本周只建议挂两个**：`notifications`（真接线）和 `search`（小改）。它们能直接改善「一句话派活之后去哪看结果」的体验，且风险最低。

---

## 4. 最薄的一刀：第一个可演示版本

### 4.1 后端新建（6 个文件 + 1 个迁移）

| 文件 | 内容 | 为什么不能省 |
|---|---|---|
| `agent_platform/storage/postgres/111_dispatch_agenda_finance.sql` + `.sha256` | `platform_dispatches`、`platform_dispatch_steps`、`platform_agenda_items`、`platform_finance_ledger`、`platform_finance_entries` | 没有表，派活/日程/记账都落不了地；财务表现在完全缺失 |
| `agent_platform/dispatch/models.py` | 数据类与状态枚举 | 计划结构必须稳定，才能测 |
| `agent_platform/dispatch/routing.py` | `capability -> agent_id` 纯函数 + 歧义候选 | 把飞书里的匹配逻辑抽成可复用、可单测的路由 |
| `agent_platform/dispatch/planner.py` | 一次模型调用 + 严格 JSON 校验 + 规则兜底 | 「一句话 -> 拆解」的核心；失败必须能降级 |
| `agent_platform/dispatch/service.py` | 建计划、确认、分步执行、状态推进、幂等 | 控制平面本体 |
| `agent_platform/dispatch/postgres.py` | 三个仓储 | 把 SQL 关在数据层，服务层可测 |
| `agent_platform/dispatch/api.py` | 4 个端点 | HTTP 适配 |

### 4.2 后端修改（5 个文件）

| 文件 | 改什么 |
|---|---|
| `agent_platform/production.py` | 在 `create_scheduler_router` 之后（约 1102 行）挂 `create_dispatch_router`；注入 `connection_factory`、`run_execution.task_service_resolver`、registry resolver、`approval_service`、planner 模型 |
| `agent_platform/scheduling/service.py` | `DEFAULT_JOBS` 加 `agenda_reminder`；加 `_job_agenda_reminder`，复用 `_notify` 与 `platform_notification_log` |
| `deploy/local_runtime.py` | 把 853-864 的直接 handler 调用改成 `SupervisedToolGateway.call_resolved`；在 `build_run_execution` 注入审批校验、审计、幂等存储；生成 `call_id`。**这是 2.4 外部电脑工具审批生效的前置，不做则审批只是纸面。** |
| `agent_platform/tools/registry_tools.py` | 四个 `ledger_*` handler 改调统一仓储（去掉硬编码 `LEDGER_ROOT`，允许 `source='system_usage'` 免凭证）；`REGISTRY_TOOL_HANDLERS` 合并新工具 |
| `agent_platform/tools/company_tools.py`（新建） | `agenda_create` / `agenda_list` / `cost_query` 三个工具：让 secretary/finance 在对话里也能直接办，而不是只靠派活层 |

### 4.3 操作电脑（1 个文件 + 1 组配置，可后置到 P0.5）

| 文件 | 内容 |
|---|---|
| `agent_platform/tools/external_desktop.py`（新建） | 外部电脑工具 CLI 适配层 + `desktop_observe` / `desktop_open` / `desktop_input` / `desktop_command` 四个 `ToolDefinition`；含 health 探针、超时/错误归一化、输出大小限制；合并进 `REGISTRY_TOOL_HANDLERS` |
| 环境配置（不新增文件） | `DESKTOP_TOOL_CMD`、`DESKTOP_TOOL_TIMEOUT_SECONDS`、`DESKTOP_TOOL_PROFILE` |

> 外部工具本体不进仓库、不由平台安装升级。若它只提供 MCP，用一个独立的 `mcp-proxy` 包成 CLI，平台仍只对接 CLI。
> 如果一周内只能保一个，保 `desktop_observe + desktop_open`（能演示「打开浏览器/应用并截屏回报」），`desktop_input` 的审批链路用现有审批中心做一次手工演示即可。

### 4.4 种子：让「公司」第一次有员工

| 文件 | 内容 |
|---|---|
| `agents/company.yaml`（新建） | 一份中央花名册：`role_id -> {name, capabilities[], tool_ids[], model_template_id}`。只在这一处声明，不在每个 Agent 里教 |
| `scripts/seed_company.py`（新建） | 读 `agents/*/ROLE.md` 正文作为 `instructions`，读 `company.yaml` 作为能力/工具；通过 `RegistryService`（`control_plane/registry.py:141`）幂等发布；同时 upsert `platform_agents` 影子行，修复 `task_dispatch` 的 `platform_tasks.agent_id` 外键问题 |

**只种 5 个角色**：`local-assistant`（默认接住）、`secretary`（日程）、`finance`（账/成本）、`ops`（运维/电脑）、`producer`（拆解咨询）。其余 9 份 ROLE.md 先留着，不作为首版演示路径。

### 4.5 前端：改现有「指令中心」，不新建页面

| 文件 | 改什么 |
|---|---|
| `frontend/src/features/quickstart/QuickStartPage.tsx` | 把「1 选择 Agent / 2 写内容 / 3 补充信息 / 4 确认」改成「一句话 + 自动路由预览 + 计划步骤 + 下达」；提交从 `/workbench/tasks` 改为 `/platform/v1/dispatch`；计划确认后再执行 |
| `frontend/src/features/quickstart/quickstart.css` | 复用现有样式，加步骤时间线与审批徽章 |

路由已经存在：`/workspace/quickstart`（`route-config.ts:31-36`），导航里已有「指令中心」（`route-config.ts:596-600`），**不需要新增路由或导航项**。

### 4.6 明确不包含

- 不改 `workflows/`、`blackboard/`、`knowledge/`、`graph/`、`marketplace/`、`digital_employees`。
- 不做复式记账、不做结账/报表准则、不做发票 OCR。
- 不自研桌面执行、不内嵌 OpenClaw；不把 `desktop_command` 暴露给 Agent；不负责外部工具的安装/升级/系统权限；不做远程桌面/多屏控制。
- 不改执行图结构（单节点 assistant + 工具循环），不迁移那 8901 行 runtime 平行实现。
- 不做 RLS、不统一三套事件队列、不做连接池；这些是后续治理项，不阻塞演示。
- 不做多 Agent 并行计划；首版串行执行，最多 3 步，失败即停在当前步。

### 4.7 演示脚本（验收口径）

1. **排日程 + 记账**：`明天下午三点提醒我和客户开会，另外记一笔 2000 元服务费，凭证用我刚上传的发票` → 生成 1 个 `platform_agenda_items`、1 个 `platform_finance_entries`、1 条提醒作业记录。
2. **算成本**：`把上周所有 Agent 的模型成本拉出来，按角色分` → 返回 `platform_usage_ledger` 聚合结果，显示 USD 与估算 CNY。
3. **派活 + 操作电脑**：`打开浏览器，搜索今天的 AI 新闻，截个图发我` → 计划 2~3 步，`desktop_open` 通过外部工具自动执行，`desktop_input` 进入审批中心，批准后由外部工具执行并回传截图资产。
4. **跨角色**：`让财务把上个月的账报给我` → 路由到 finance，`ledger_report` 返回真实数据，而不是模型编造。

---

## 5. 风险与验证

### 5.1 风险表

| 风险 | 影响 | 规避/验证 |
|---|---|---|
| 调度器 `DEFAULT_JOBS` 新增作业写错，启动即异常 | 平台起不来 | 作业初始化失败已被 `start()` 捕获并只记日志（`scheduling/service.py:160-168`）；单测覆盖 `_job_agenda_reminder` 正常/空/异常三分支 |
| 计划模型输出非法 JSON / 幻觉角色 | 派错人或派不出去 | 严格 schema + `capability` 必须在注册表白名单；解析失败回落规则模板；最多 3 步；未解析角色则整单停在 `planned` |
| 一句话默认执行高风险动作 | 误操作 | 两段式确认；L2 必须审批，L3 直接 `skipped`；审批 digest 绑定 actor/resource/parameters（`approval/policy.py:31-45`） |
| 外部工具被错误参数/恶意输入驱动 | 误伤主机 | 固定可执行文件与动作枚举、无 shell、输入 schema 校验；L2 审批绑定归一化参数，L3 永不暴露给 Agent；`resource_resolver` 只认服务端推导的资源 |
| 外部工具不可用或版本不兼容 | 电脑步骤失败、演示中断 | `probe()` 健康探针 + 30 秒缓存；不可用时步骤标记 `skipped` 并给安装/启动提示；不回退自研自动化，不静默安装 |
| 外部工具超时后副作用未知 | 重复点击/重复输入 | 启动前 `claim` effect；超时标记 failed 并进入 tool-effect 对账；不自动重试；`idempotency_key` 透传外部工具 |
| Gateway 接线改变现有工具行为 | 现有 Agent 调工具失败 | 当前工具风险全为 L0/L1（`registry_tools.py:1120-1242`），不需要审批；单测覆盖每个现有工具的 `call_resolved` |
| 财务表迁移与既有 135 个迁移冲突 | 迁移失败 | 新编号 111，带 `.sha256`；`scripts/validate_migrations.py` 只读校验；在空 PG 16 上全量跑一遍 |
| `task_dispatch` 的 `platform_tasks` 外键 | Agent 间转派失败 | 种子脚本 upsert `platform_agents` 影子行（`028...:27`）；或后续迁移删除该 FK，二选一 |
| 配额成本 USD vs 财务 CNY | 账实不符 | 没有配置汇率时只记原币并标「估算」；汇率作为显式配置，不内置猜测 |
| 多租户串数据 | 严重 | 所有新表带 `tenant_id`，仓储每个方法第一个参数是 tenant；单测覆盖跨租户拒绝；RLS 不在本期 |
| 沙箱无 docker/依赖 | 无法端到端验证 | 本环境只做静态/单测；端到端在用户机器上按 5.3 执行，结果如实标注 |

### 5.2 本沙箱能做的验证（静态 + 单测）

```bash
# 后端语法与导入
python -m compileall agent_platform/dispatch agent_platform/tools/company_tools.py \
  agent_platform/tools/external_desktop.py scripts/seed_company.py

# 迁移文件名/校验和（不需要数据库）
python scripts/validate_migrations.py --directory agent_platform/storage/postgres

# 新增纯函数与服务单测（用假仓储/假任务中心端口/假子进程）
python -m pytest tests/test_dispatch_routing.py tests/test_dispatch_service.py \
  tests/test_agenda_service.py tests/test_finance_ledger.py \
  tests/test_external_desktop_adapter.py -q

# 外部桌面适配器重点覆盖：digest 归一化前后一致、超时杀进程、非零退出、
# 非法 JSON、可执行文件缺失、health 不可用、L2 未审批时绝不启动子进程

# 前端门禁
cd frontend && pnpm typecheck && pnpm lint && pnpm test && pnpm build
```

**能证明**：路由函数、计划 schema、状态机、仓储 SQL 形状、外部工具 CLI 协议的解析与错误归一化、`action_digest` 稳定性、前端类型与构建、迁移命名。
**不能证明**：worker 真的 claim 了 Run、外部电脑工具真的被调用、审批真的消费、飞书真的收到、桌面真的被操作。

### 5.3 有 PG/Redis/MinIO 的机器上做的端到端验证

```bash
# 1. 迁移
PG_DSN=... ./scripts/migrate_postgres.sh

# 2. 起服务（仓库自带的本地入口；外部电脑工具必须已安装并可执行）
LOCAL_OBJECT_STORAGE_DIR=/tmp/fde-files \
DESKTOP_TOOL_CMD=/absolute/path/to/openclaw \
DESKTOP_TOOL_TIMEOUT_SECONDS=30 \
  python -m uvicorn deploy.local_app:app --host 127.0.0.1 --port 8000

# 3. 种公司
python scripts/seed_company.py --tenant fde

# 4. 一句话派活
curl -s -X POST http://127.0.0.1:8000/api/platform/v1/dispatch \
  -H 'content-type: application/json' \
  -d '{"text":"明天下午三点提醒我和客户开会，另外记一笔 2000 元服务费"}'

# 5. 一句话派活（电脑操作）
curl -s -X POST http://127.0.0.1:8000/api/platform/v1/dispatch \
  -H 'content-type: application/json' \
  -d '{"text":"打开浏览器，搜索今天的 AI 新闻，截个图发我"}'

# 6. 查结果
curl -s http://127.0.0.1:8000/api/platform/v1/dispatch/<dispatch_id>
psql "$PG_DSN" -c "select * from platform_dispatch_steps order by created_at desc limit 5"
psql "$PG_DSN" -c "select * from platform_agenda_items order by created_at desc limit 5"
psql "$PG_DSN" -c "select * from platform_finance_entries order by created_at desc limit 5"
psql "$PG_DSN" -c "select * from platform_tool_audit order by created_at desc limit 20"
psql "$PG_DSN" -c "select * from platform_tool_effects order by updated_at desc limit 20"
psql "$PG_DSN" -c "select * from platform_approvals where status='pending'"
```

**通过标准**：
- `platform_dispatches.status` 从 `planned` 走到 `succeeded`（或 `partial` 且有明确失败步）。
- 任务类步骤的 `run_id` 在 `platform_runs` 里能查到，且 `platform_runs.created_by` 是发起人。
- 日程条目出现在 `platform_agenda_items`，提醒作业在 `platform_scheduled_job_runs` 有记录。
- 记账流水在 `platform_finance_entries`，且 `source_ref` 不重复。
- 电脑操作在 `platform_tool_audit` 有 `started/succeeded/denied` 记录；L2 操作在 `platform_approvals` 有待审记录，批准前 `platform_tool_effects` 没有 `succeeded`。
- 把 `DESKTOP_TOOL_CMD` 指向一个不存在的路径重启，电脑步骤应变成 `skipped`/`unavailable`，其余步骤不受影响，且没有回退到任何自研执行或 shell。

### 5.4 已知但本期不解决

- `deploy/local_app.py:12-14` 仍硬编码 `/Users/longyi/...`，换机需 `LOCAL_OBJECT_STORAGE_DIR` 覆盖。
- 135 个迁移、0 条 RLS；多租户仍靠仓储手写 `WHERE tenant_id`。
- 三套事件队列并存；本期日程提醒复用调度器，不新增队列。
- `runtime/` 8901 行平行实现继续存在；本期只在 `deploy/local_runtime.py` 一处接回 Gateway，不动 runtime 包。
