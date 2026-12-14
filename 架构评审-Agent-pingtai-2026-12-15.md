# Agent-pingtai 架构评审

> 评审对象：团队仓库 Agent-pingtai（分支 `trae/agent-1b1bb15b058cacaa`，HEAD `9964492`）
> 评审视角：模块边界与依赖、关键链路闭环度、存量问题的结构性判断、改造路线
> 评审方式：**只读**。未改代码、未提交、未动 git 状态。
> 证据口径：全部结论来自静态分析（AST 依赖图 + 定点阅读）+ 局部可运行的 unittest。沙箱无 `fastapi`/`pytest`/`docker`，**没有跑过服务、没有跑全量测试**，涉及运行时的判断已逐条标注"未运行验证"。

---

## 0. 结论先行

**一句话**：治理面（契约、配额、身份、Outbox）是一套完整且设计质量很高的"治理框架"，但**生产装配层没有穿过这套框架**——真正的 Agent 执行图写在 `deploy/local_runtime.py` 里，工具调用直连 handler，导致工具安全网关、审批消费、事件消费者三条治理链路在生产上是断的；同时约 **28% 的代码（104 个文件 / 22,222 行）没有生产引用方**，只被测试或完全无人引用。

| # | 结论 | 关键证据 | 等级 |
|---|------|---------|------|
| 1 | 生产 Agent 执行图（LangGraph 节点、工具分发）实现在 `deploy/`，不在 `agent_platform/runtime/`；平台包只提供适配器与契约 | `deploy/local_runtime.py:578` `_graph_factory`；`:853` `REGISTRY_TOOL_HANDLERS.get(tool_name)` | **高**（架构倒置） |
| 2 | 工具安全网关在生产路径上**未被装配**：`SupervisedToolGateway` 全部构造点都在 `tests/`，模型返回的工具名不做 Run 内白名单校验、不走审批、不走风险策略 | `agent_platform/tools/gateway.py`（445 行）无生产构造点；`deploy/local_runtime.py:838-866` | **高**（治理失效） |
| 3 | 配额计量是**唯一真正闭环**的治理链路，且是 fail-closed 设计 | `models/runtime_router.py:588` reserve / `:807` settle / `:661` 预留保留；`production.py:245` + `api/app.py:517` 启动过期回收 | 低（可作范式） |
| 4 | 事件 Outbox 设计优秀，但**三套队列并存**，其中两处是"只写不读/写了没人消费" | `blackboard/postgres_repository.py:103`（只写）；`runtime/postgres_lifecycle.py:350` + `memory/event_handler.py:227`（无调用方） | **高**（半闭环） |
| 5 | 多租户隔离 100% 靠应用层 `WHERE tenant_id=%s`，**135 个迁移里 0 条 RLS**，数据库只有一个 DSN/角色 | `grep "ROW LEVEL SECURITY" agent_platform/storage/postgres/` → 0；`production_config.py:116` 单 DSN | 中（无纵深防御） |
| 6 | 组合根是 104 个关键字参数、其中 93 个标注 `Any`，没有依赖容器与端口类型 | `api/app.py:72` | 中（可维护性） |
| 7 | 数据访问没有仓储抽象层：18 个一级包直接 `import psycopg`，**21 处 `AsyncConnection.connect`，0 处连接池** | 见 §1.6 | 中（性能/一致性） |
| 8 | 存量：104 文件 / 22,222 行无生产引用（28 个零引用）；44 个 router 中 14 个从未装配 | 见 §3 | 中（结构性） |
| 9 | legacy 残留实测：12 个测试引用已删模块，11 个 import 失败、1 个跳过；README 仍在教用户跑 `agency.py` | 实测 `python -m unittest tests.test_blackboard` → FAILED；`README.md:29-119` | 低（影响面可控但显眼） |
| 10 | 硬编码个人路径不只在 `deploy/`，**平台包内也有** | `agent_platform/tools/registry_tools.py:562` `LEDGER_ROOT = "/Users/longyi/FDE工程/finance"` | 中（换机即坏） |

---

## 1. 模块划分与真实依赖

### 1.1 规模基线（实测）

| 维度 | 数值 |
|---|---|
| `agent_platform/` | 365 个 `.py` / 80,499 行 / 37 个一级包 |
| 其中最大三块 | `api/` 50 文件 11,373 行、`observability/` 41 文件 7,764 行、`runtime/` 30 文件 8,901 行 |
| 迁移脚本 | 135 个 `.sql`，编号 001–110（编号有重复：如 044 有 4 个、038/041/077/079 各 3 个） |
| 测试 | 495 个文件 |
| 前端 | 143 个 ts/tsx / 31,021 行 |

### 1.2 分层实况：名义四层，实际两层半

仓库的**设计意图**是四层（从 `agent_platform/contracts.py` 头部注释可读）：

```
契约内核   contracts.py（纯标准库，可脱离 PG/Redis/LLM 测试）
领域服务   identity / quotas / knowledge / memory / blackboard / events / approval ...
适配器     models / tools / storage / connectors / gateway / runtime 的 *_postgres / *_mcp
组合根     api/app.py（FastAPI） + production.py（生产） + deploy/local_runtime.py（执行图）
```

**实际**是：契约内核确实是干净的（`contracts.py` 只依赖标准库，被 15 处非测试代码引用），但**适配器层与组合根层被同一个 `deploy/` 目录穿透**——`deploy/local_runtime.py`（1,024 行）同时承担了"执行图实现 + 工具分发 + 会话历史读取 + 定价表 + 密钥解析"，而 `agent_platform/runtime/` 里对应的 8,901 行大部分是**没有被执行图用到的平行实现**。

### 1.3 边界清晰的部分（可以保留并作为改造的锚点）

1. **`agent_platform/contracts.py`**：纯 stdlib 领域契约（`BlackboardEntry`、`RunContext`、`Scope`），被 `runtime` / `blackboard` / `workflows` / `models` 复用，是最干净的内核。
2. **`agent_platform/events/`（2,322 行）**：Outbox → Redis Streams → 幂等消费，接口全是 `Protocol`（`outbox.py:22-45` 的 `OutboxStore`/`EventTransport`），不依赖具体实现，可单测。
3. **`agent_platform/identity/resource_scope.py`（100 行）**：`ResourceScopeAuthorizer` 是**唯一** fail-closed 的人和机器统一授权入口（`:37-58`），先校验 `principal.tenant_id == scope.tenant_id`，再落到 RBAC。
4. **`agent_platform/quotas/service.py` + `harness.py` + `models/runtime_router.py`**：见 §2.3，闭环质量最高的部分。

### 1.4 互相穿透的地方（按危害排序）

| 类型 | 具体 | 证据 |
|---|---|---|
| **架构倒置**：执行图在部署目录 | LangGraph 的 `assistant` 节点、5 轮工具循环、会话历史拼装、空回复兜底、定价表全部在 `deploy/local_runtime.py` | `deploy/local_runtime.py:578-1024` |
| **层间直穿**：图节点直连数据库 | 图节点内 `psycopg.AsyncConnection.connect` 读 `platform_messages`，绕过 `PostgresSessionRepository` | `deploy/local_runtime.py:552,655` |
| **治理绕过**：工具分发不看白名单 | 模型返回什么工具名就执行什么，仅靠"给模型看的 available_tools"做软约束 | `deploy/local_runtime.py:838-866`（`available_tools` 在 `:673-682` 只是提示） |
| **重复实现**：两套 Context Overflow | `models/context_overflow.py`（在用）与 `quotas/context_overflow.py`（145 行，仅测试引用），二者都定义 `ContextOverflowError` 但语义不同 | `runtime_router.py:19` vs `quotas/context_overflow.py:17` |
| **重复实现**：两个"网关"概念 | `gateway/`=按 Run 挂载 MCP ASGI 端点；`tools/gateway.py`=工具安全网关；`runtime/tool_gateway.py`=第三种（304 行，**零生产引用**） | `runtime/tool_gateway.py` 全仓仅 `tests/` 引用 |
| **重复实现**：三套事件队列表 | `platform_outbox`、`blackboard_event_deliveries`、`knowledge_cache_invalidations` | 见 §2.2 |
| **双向包依赖**（文件级无循环，包级成环） | `observability↔runtime`、`runtime↔tools`、`control_plane↔sandbox↔tools`、`quotas→runtime`、`connectors↔control_plane` 等 11 组 | AST 分析：文件级 SCC=0，包级双向对=11 |
| **API 层裸 SQL** | `admin.py:13` 处、`office.py:9` 处、`observability.py:6` 处直接写 SQL | `grep -c "SELECT|INSERT" agent_platform/api/*.py` → 42 |
| **双 Principal** | `identity/models.py:Principal` 与 `knowledge/contracts.py:116:KnowledgePrincipal` 两套身份表示 | 需要 `api/knowledge_*.py` 全部做二次转换 |
| **三种授权写法** | ① 注入 authorizer 回调；② 路由内局部 `can_manage` 闭包；③ API 层直查 `identity_repository.has_permission` | `identity/resource_scope.py:37` / `api/knowledge_assets.py:30` / `api/admin.py:29-49` |

> 关于循环依赖：文件级 Tarjan 分析**没有发现任何 import 环**（SCC 为空），说明"包级成环"目前是设计层面的耦合而非 import 期风险，可以放心在后续改造中逐步解耦，不需要紧急处理。

### 1.5 组合根：104 个参数里有 93 个 `Any`

```python
# agent_platform/api/app.py:72
def create_platform_app(
    *, identity: IdentityService, identity_repository: Any,
    knowledge: KnowledgeService, memory: MemoryService, redis: Any,
    ...
    quota_manage_authorizer: Any | None = None,
    ...
) -> FastAPI:
```
- 参数 104 个，`Any` 标注 93 个（AST 实测）。
- 后果：**装配错误的发现时机被推到运行时**。`api/app.py` 里大量 `if x is not None: include_router(...)`，于是"漏装一个 authorizer"不会有类型错误，只会表现为某个 403 分支静默失效。
- 好消息：现有代码已经用**启动期断言**部分补偿（如 `api/app.py:210-224` 强制 `allowed_origins` 必须是精确 HTTPS 源、`api/app.py:690-710` 强制各 worker 必须暴露 `start/stop`），说明作者已意识到问题，只是用异常代替了类型。

### 1.6 数据访问：没有存储层，没有连接池，没有 RLS

| 事实 | 证据 |
|---|---|
| 18 个一级包直接 `import psycopg`（control_plane 7、runtime 5、graph 4、observability 4、tools 4…） | AST 统计 |
| **21 处 `AsyncConnection.connect(...)`，全仓 0 处连接池**（`requirements` 里装了 `psycopg[binary,pool]` 但从未 import `psycopg_pool`） | `grep -rn "AsyncConnection.connect" agent_platform/` → 21；`grep -rn psycopg_pool` → 0 |
| 每次仓库方法调用都新建连接 | `identity/postgres.py:28-34` `from_dsn` 返回的工厂每次 `connect()` |
| 135 个迁移中 **0 条** `ROW LEVEL SECURITY` | `grep -rl "ROW LEVEL SECURITY"` → 0 |
| 单 DSN / 单数据库角色 | `production_config.py:116` |

风险判断：
- **连接池缺失**是当前最直接的容量风险。`production.compose.yaml` 设 `WEB_CONCURRENCY: 2`，每个请求链上可能触发 3-5 次仓库调用（身份上下文、Run、配额、审计），即 2×N 个 TCP 连接直连 PG。压测前必须先补池，否则会先撞 PG `max_connections` 而不是业务瓶颈。
- **无 RLS** 意味着任何一处漏写 `WHERE tenant_id=` 就是跨租户泄漏，且没有第二道防线。这不是"现在必须改"，但要在"越权回归测试"上补足。

---

## 2. 关键链路设计：是否真的闭环

### 2.1 多租户与身份权限 —— 闭环度约 80%，风险在"表示不统一"

**链路实际走向**（已验证）：

```
请求 → PublicApiContractASGIMiddleware(限流 120/60s)
     → IdentityASGIMiddleware(会话 Cookie/CSRF/CORS/服务身份)   identity/http.py:120
     → AuditRequestASGIMiddleware(审计，位于身份内层以便拿到 principal)
     → 路由: principal = request.state["identity.principal"]
     → 授权: ResourceScopeAuthorizer.authorize(principal, scope)  identity/resource_scope.py:37
     → 仓库: WHERE tenant_id=%s
```

**做得好的**：
- 授权入口只有一个 `ResourceScopeAuthorizer`，且**先比对租户**再查 RBAC（`:42`），人和机器（`ServicePrincipal`）同一条路径。
- Cookie 强制 `__Host-` 前缀、双提交 CSRF、精确 HTTPS Origin 白名单（`identity/http.py:58-101`、`api/app.py:210-224`）。
- 限流用 Redis 原子 Lua 脚本（`identity/http.py:26-56`），多实例下不会退化成进程内计数。

**风险点**：
1. **无 RLS + 单 DB 角色**（§1.6）：隔离强度完全取决于每处 SQL 都记得写 `tenant_id`。
2. **双 Principal 表示**：`knowledge/contracts.py:116` 的 `KnowledgePrincipal` 与 `identity/models.py` 的 `Principal` 需要显式转换，转换点散落在 `api/knowledge_*.py`，一旦某处转换时丢了 `project_ids` 就是越权读。
3. **授权写法三种并存**（§1.4），第三种（`api/admin.py` 直查权限）绕过了统一入口。
4. **`LOCAL_OWNER_EMAIL` 是把"未认证请求降级为 owner"的开关**：`identity/http.py:361-364` 在无会话时回退 `local_principal`。生产 compose 未设置该变量（已核对 `deploy/production.compose.yaml` 环境段），但它是纯 env 开关，一旦误配就是全站无鉴权。
5. `auth_enabled` 的默认值由"是否传了 identity"推导（`api/app.py:187-207`），生产侧因为 `production.py:934` 传了 `identity_service` 所以默认开启（已核对，**这是安全的**），但这种"默认开/关取决于装配参数"的推导方式在改造时要显式化。

### 2.2 事件与存储（Outbox / Redis Streams）—— 机制优秀，接线断裂

**机制本身是这套代码里质量最高的部分**：

| 设计点 | 证据 |
|---|---|
| 抢占用 `FOR UPDATE SKIP LOCKED` + 租约 + 重试退避 + 死信 | `events/outbox.py:56-95` |
| **发布前先写审计，审计不可用就不发布**（fail-closed） | `events/outbox.py:219-234` |
| 发布**不裁剪** stream（避免删掉未 ACK 的 PEL） | `events/redis_streams.py:47-51`；显式 `trim_acknowledged` 在 `:200-240` |
| 消费端强制 `tenant/event` 复合幂等键 | `events/consumer.py:50-64` |
| 标记 published 失败时视为"可能重复"，消费者按 event_id 去重 | `events/outbox.py:265-278` |

**但是接线有三处断裂**：

1. **`memory.extraction.requested` 有生产方、无消费方（半闭环）**
   - 生产：Run 成功时在同一事务写 outbox（`runtime/postgres_lifecycle.py:346-355`）。
   - 消费：`create_memory_extraction_event_worker()` 定义在 `memory/event_handler.py:227`，**全仓无调用方**（`grep` 仅命中定义与 `api/app.py` 的参数占位）。
   - 结果：事件被 relay 发进 Redis，没有任何 consumer group 读它；`api/app.py:697` 那个 `memory_extraction_event_worker` 参数在生产从未被传入。记忆抽取实际只走同步 HTTP 路径（`api/sessions.py:299`）。
   - 影响：既是"写了没人要"的无效负载，也让"记忆抽取是异步兜底"这一设计承诺落空。

2. **`blackboard_event_deliveries` 只写不读**
   - 写入：`blackboard/postgres_repository.py:103`。
   - 读取：**零处**。SSE 与回放读的是 `blackboard_events`（`blackboard/replay.py:54-87`）。
   - 配套的 `blackboard/event_delivery.py`（`BlackboardEventDeliveryStore`，带租约/栅栏/重投）没有生产消费者。
   - 结果：这张表会单调增长，而"租约投递"能力实际未被使用。

3. **三套队列机制并存**，同一类"领域事件"走了三条不同的可靠性方案：
   - `platform_outbox` → Redis Streams（全平台主通道）
   - `blackboard_event_deliveries` → 无人消费（PG 租约队列）
   - `knowledge_cache_invalidations` → PG 队列 + `NOTIFY knowledge_cache_invalidation`（`knowledge/acl_invalidation_worker.py:18`），**仓库内没有任何 LISTEN 方**

   其中只有 `knowledge_cache_invalidations` 的消费端是真正启动的（`production.py:820` 构造、`:1073` 启动），但它的下游 `NOTIFY` 监听方在仓库外。

4. **relay 在两个进程里同时跑**（不算 bug，但要知情）：`production.py:807-818` 构造 relay → `api/app.py:709` 挂到 API lifespan；同时 `worker.py:67` 又构造一份并启动。`SKIP LOCKED` 保证安全，代价是重复轮询与审计写入翻倍。注释（`production.py:807-810`）说明这是为"本地/单实例部署不出现有事件没人发"而故意为之——**这是权衡，不是错误，但它是"进程边界模糊"的直接体现**。

### 2.3 配额计量 —— 唯一真正闭环的治理链路

**完整链路**（逐段验证过）：

```
API/Worker 入口 → 运行队列 + worker 池并发槽（DB 权威）
   quotas/concurrency.py + runtime/workbench_tasks.py:875
   → 模型调用前 reserve（按 token/成本预估）        models/runtime_router.py:588
   → 预留带租约 + 心跳续租                          quotas/service.py:507 `reservation_lease`
   → provider 返回后按 reported usage settle        models/runtime_router.py:807
   → 结果不确定（超时/流式中断）→ 保留预留并禁止 fallback  :661-680
   → 过期预留由后台 worker 回收                     production.py:245 + api/app.py:517
```

**质量评价**：这是全仓最好的设计。它明确拒绝"缺失 usage 就当 0"（`quotas/harness.py:73-83`），明确区分"能证明没派发"与"结果未知"（`:176-190`），并且在 `runtime_router.py:661-680` 把"结果不确定时保留预留、禁止重试第二次"写成了硬约束。这类 fail-closed 语义在大多数平台里是缺失的。

**风险点**：
1. **计量维度只覆盖模型 token/成本**。工具成本（`estimate_tool_cost_usd`）与存储字节（`measure_storage_bytes`）只存在于 `QuotaEnforcedHarnessAdapter`（`quotas/harness.py:31-33`），而**这个适配器在生产没有被装配**——`runtime/harness_factory.py:11` 的 `compose_quota_enforced_harness` 全仓仅被测试引用。于是"工具成本/存储配额"是设计存在、计量不存在。
2. **定价表写在部署代码里**：`deploy/local_runtime.py:459-500` 硬编码 5 个模型价目（含 SenseNova / Ollama）。`quotas/pricing_store.py`（173 行）全仓零引用。改价要改代码发版，且与"定价治理应属于平台"的设计矛盾。
3. **公平调度是进程内的**：`quotas/admission.py` 的 `_conditions`/`_queues` 都在内存（`:44-47`，注释已声明"跨 worker 的硬上限由共享预留保证"）。在 `WEB_CONCURRENCY=2` + 多副本下，"租户间轮转公平"只在单进程内成立。
4. **`quotas → runtime` 反向依赖**：`quotas/production_worker.py:15` 直接 import `runtime.workbench_tasks.RunExecutionWorker`，让本应是叶子能力的配额包依赖了运行时。

### 2.4 工具安全网关 —— 设计最完整，生产最不闭环（最关键风险）

**设计侧**（`tools/gateway.py` 445 行 + `approval/` + `security/audit.py`）：
- 风险等级由服务端给定，模型不能自称低风险（文件头注释 `tools/gateway.py:1-6`）。
- 审批一次性消费：`ApprovalVerifier.consume(tenant_id, approval_id, action_digest, policy_version)`（`:31-39`）。
- 审计 sink 失败必须阻止执行（`AuditSink` 协议注释 `:41-58`）。
- 副作用幂等：`tools/idempotency.py` 的 `ToolEffectStore`。

**生产侧实际发生的事**：

```python
# deploy/local_runtime.py:853-866
handler = REGISTRY_TOOL_HANDLERS.get(tool_name)     # ← 只按名字取，不校验是否在 agent 的 tool_ids 内
if handler is None:
    tool_result = {"error": f"tool {tool_name} not available"}
else:
    tool_result = await _run_tool_handler(handler=handler.handler, ...)   # ← 直接调用，无审批/无风险策略/无幂等
```

`available_tools`（`:673-682`）只是**发给模型的提示**，不是执行期校验。也就是说：一旦模型返回一个 agent 未授权的工具名，代码会照常执行。

同时：
- `SupervisedToolGateway(` 的**全部**构造点在 `tests/`（`test_tool_gateway.py` 等 9 处），生产零构造。
- `agent_platform/runtime/tool_gateway.py`（304 行）也是另一套"中心化工具边界"，零生产引用。
- 审批消费的唯一实现是 `approval/postgres.py:17` 的 `consume`，而它**唯一的调用点是 `tools/gateway.py:314`**——即只在那个"生产未构造"的网关内部被调用。`api/approvals.py` 只能"创建/审批/撤销"，审批结果不会影响任何工具执行。
- 只有 `@audit_tool(...)` 装饰器（`tools/registry_tools.py`）提供事后审计，属于"记录"而非"准入"。

**结论**：审批中心、工具网关、风险策略这三块在 UI/API 与文档上都存在，但**执行期不生效**。这是本次评审中优先级最高的问题——它决定了"带审批/审计治理"这个产品定位是否成立。

---

## 3. 存量问题的结构性判断

把存量问题分成三类，处理方式完全不同。

### 3.1 A 类：纯清理（机械替换，低风险，随时可做）

| 项 | 证据 | 影响面 |
|---|---|---|
| 11 个测试引用已删的 `db`/`agency` | 实测：`test_blackboard/test_memory/test_state/test_sync/test_vectors/test_erd/test_concurrency/test_import/test_ratelimit/test_feishu_commands/test_message_gate` 全部 `FAILED (errors=1)`；`test_contract` 优雅跳过 | 直接让 CI 的 `unittest discover`（`.github/workflows/ci.yml:184`）报错 |
| README 只描述已删除的 CLI | `README.md:29-119` 全在讲 `agency.py` / `console.py`，`:118-119` 还在目录结构里列这两个文件 | 新人第一次接触仓库即被误导；这是"文档与代码脱节"最大单点 |
| 根目录售前/组织材料 | `company/`、`clients/`、`FDE-*.md`、`宣传资料/`、`演示demo/`、`项目介绍PPT/`、`dashboard.html`、`platform-ui/` | 干扰"什么是平台代码"的判断，不阻塞构建 |
| 个人绝对路径 | `deploy/local_app.py:13`、`deploy/service/*.plist`（3 个）、`scripts/git-sync.sh:6`、`scripts/run_feishu_listener.sh:4` | 换机即坏；`local_app.py` 有 env 覆盖，plist/脚本没有 |
| **平台包内的个人路径** | `agent_platform/tools/registry_tools.py:562` `LEDGER_ROOT = "/Users/longyi/FDE工程/finance"` | **这条不属于 deploy**，属于平台代码硬编码，风险高于上面几项 |
| 包内混入测试文件 | `agent_platform/models/test_model_adapter_timeout_retry.py` | 会被打进 wheel；pytest 默认规则可能重复收集 |
| 前端死文件 | `frontend/src/routes.ts`（32 行，**零 import**），真实路由表是 `frontend/src/routes/route-config.ts`（863 行） | 两套路由易改错对象 |
| 迁移编号重复 | 135 个迁移只用到 001–110，044 有 4 个文件、038/041/077/079 各 3 个；执行器按完整文件名做幂等键并按键名字典序执行（`scripts/migrate_postgres.sh:27-40`） | 当前可运行，但"同一编号无作者顺序"，回放/重建环境和新增迁移时容易踩顺序假设 |

> 关于 legacy 的完整影响面：`agency/`（8 个跟踪文件，只有配置/计划 JSON，**不是代码**）和 `finance/`（2 个 JSON）仍在仓库里，而 `tests/*` 期望的是 `agency` **Python 模块**和 `db` 模块——两者都不存在。所以这 11 个测试不是"改个 import 就能修"，而是**对应的被测代码已经整体删除**，正确处置是删除测试，不是修测试。

### 3.2 B 类：能力库未装配（需要产品决策，不能当垃圾删）

AST 分析：**104 个文件 / 22,222 行没有生产引用方**，其中 28 个**零引用**（连测试都没有）。抽样核验过的典型：

| 模块 | 行数 | 现状 |
|---|---|---|
| `runtime/tool_gateway.py` | 304 | 仅测试 |
| `runtime/harness_factory.py` | 36 | 仅测试（配额 harness 装配入口） |
| `business_automation.py` | 256 | 仅 `test_business_automation.py`；文件内直接 `from fastapi import APIRouter`，领域模块自带 HTTP 层 |
| `business_transactions.py` | 366 | 仅测试 |
| `value_management_postgres.py` | 344 | 零引用 |
| `quotas/context_overflow.py` | 145 | 仅测试（与 `models/context_overflow.py` 重复） |
| `quotas/pricing_store.py` | 173 | 零引用 |
| `gateway/service.py` + `gateway/postgres.py` | 219 | 零引用（按 Run 挂载 MCP 端点） |
| `security/permission_runtime.py` / `kms_envelope.py` / `vault_kv_v2.py` / `emergency_isolation.py` | 约 500 | 零生产引用 |
| `api/search.py` / `marketplace.py` / `supply_chain*.py` / `notifications.py` 等 14 个 router | — | **定义但从未 `include_router`** |

判断：这批代码的**质量普遍不低**（大量 fail-closed 校验、显式协议），问题不是"写得差"而是"没接线"。处置必须由产品定夺：要么明确排期接线（工具网关、KMS、MCP 端点属于这一类），要么整体移入 `docs/` 或独立分支归档。**现在不要删**——删掉会连带删掉它们守护的测试，而它们是未来接线的现成资产。

### 3.3 C 类：设计债（必须重构，不能靠清理解决）

1. **执行图在 `deploy/`**（§1.4/§2.4）：平台边界外的核心逻辑，导致"平台能力"与"某次部署"绑定。修法是把 `_graph_factory` 迁到 `agent_platform/runtime/`，`deploy/` 只保留参数与密钥注入。
2. **组合根 104 参数**（§1.5）：应改为按领域聚合的 `Ports` dataclass（identity/quota/tool/knowledge 四组），把 `Any` 换成 `Protocol`。
3. **三套事件队列**（§2.2）：`blackboard_event_deliveries` 与 `knowledge_cache_invalidations` 要么统一到 outbox，要么明确文档化为"内部队列表"并补消费方。
4. **无连接池 / 无 RLS**（§1.6）：前者是容量债（先修），后者是隔离债（后修，需要配合回归测试）。
5. **双 Principal + 三种授权写法**（§2.1）：应统一为单一 `Principal` + `ResourceScopeAuthorizer` 唯一入口。

---

## 4. 改造路线

原则：**先止血、再清扫、后重构**；每一步独立可回滚；**不追求一次性架构整洁**。

### 第 0 步（止血，优先级最高）：让工具调用穿过治理边界

- **做什么**：把 `deploy/local_runtime.py:838-866` 的直接 handler 调用改为经过 `SupervisedToolGateway`；执行前校验 `tool_name ∈ agent_definition.tool_ids`，接入 `ApprovalVerifier.consume` 与 `ToolEffectStore`。
- **影响面**：单个函数（`assistant` 节点内的 tool_calls 分支）+ 装配处传入 gateway/approval/audit 三个依赖。不涉及 API 契约。
- **验证**：
  1. 新增负面测试：模型返回未在 `tool_ids` 内的工具名 → 必须拒绝（当前会执行）。
  2. 复用现有 `tests/test_tool_gateway.py`、`test_approval_execution_binding.py` 的断言，把 `SupervisedToolGateway` 从"仅测试构造"变为"生产构造"。
  3. 手工验证：创建一个高危工具的审批请求，未审批前调用应被拒。
- **风险**：低-中。唯一风险是某些现存 agent 依赖"能给任意工具"的行为，会从"能跑"变成"403"。建议先用 dry-run 日志（记录被拦截的工具名）观察一周再硬拦截。

### 第 1 步（清扫）：低风险机械项打包成一个 PR

- 删除 11 个 legacy 测试（**不是修**，被测代码已不存在）；同时修正 `.github/workflows/ci.yml:184` 的 discover 噪音。
- 重写 `README.md`：以 `deploy/local_app.py` + `frontend/` 为真实入口，把"Legacy v1 archive"章节移到文末或删除。
- 把根目录售前材料（`company/`、`clients/`、`FDE-*.md`、`宣传资料/`、`演示demo/`、`项目介绍PPT/`、`dashboard.html`、`platform-ui/`）移出平台仓库。
- 清理硬编码路径：`deploy/local_app.py:13` 改必填 env；`deploy/service/*.plist` 与 `scripts/*.sh` 参数化；**`agent_platform/tools/registry_tools.py:562` 改为 env/配置注入**。
- 删 `frontend/src/routes.ts`（零引用）。
- **验证**：`python -m unittest discover -s tests -t .`（在装好依赖的环境）应减少 11 个 error；`grep -rn "/Users/" --include=*.py .` 应为 0；前端 `pnpm build && pnpm test` 通过。
- **风险**：极低。唯一注意点是 `registry_tools.py` 的 `LEDGER_ROOT` 若真有数据依赖，需要迁移期兼容开关——但既然换机就坏，说明生产并未真依赖它。

### 第 2 步（收敛组合根）：104 → 4 组 Ports

- **做什么**：在 `agent_platform/api/` 下定义 `IdentityPorts` / `QuotaPorts` / `ToolPorts` / `KnowledgePorts` 四个 dataclass（字段用 `Protocol` 而非 `Any`），`create_platform_app` 只接收 4 个参数。
- **影响面**：`api/app.py`（774 行）、`production.py`（1,203 行）、`deploy/local_app.py`。纯装配层，不动业务逻辑。
- **验证**：现有 API 契约测试（`test_public_api_contract*`、`test_api_*`）全绿即可证明等价；用 `mypy` 对 4 个 Ports 做类型检查，把"漏装 authorizer"从运行时错误前移为类型错误。
- **风险**：中。建议**分领域逐个收敛**（先 quota，再 tool），每次一个 PR。

### 第 3 步（事件面统一）：把"半闭环"补成闭环

- 决策点一：`memory.extraction.requested` —— 要么在 `production.py` 里装配 `create_memory_extraction_event_worker()`（代码已存在，只缺一行装配），要么停止写这个事件。**推荐前者**，因为它已经写好了 handler 与幂等。
- 决策点二：`blackboard_event_deliveries` —— 若无计划使用，删除写入（`blackboard/postgres_repository.py:103`）与 `event_delivery.py`；若计划使用，补一个 worker。
- 决策点三：`knowledge_cache_invalidations` 的 `NOTIFY` 监听方在仓库外，需要在 `docs/` 里写清"谁负责 LISTEN"。
- **验证**：Redis 上 `agent-platform:*` stream 的 consumer group 存在且 lag 收敛；`platform_outbox` 的 `published_at IS NULL` 行数稳定在低位；`blackboard_event_deliveries` 不再增长。
- **风险**：中。事件链路改动最容易引入"重复消费/漏消费"，务必先确认消费端幂等键（现有 `event_idempotency_key` 已够用）。

### 第 4 步（数据访问）：连接池 → 仓储接口

- 先只做**连接池**：新增一个 `PostgresPool` 适配器，把 21 处 `AsyncConnection.connect` 的 `connection_factory` 统一指向池；业务代码签名不变（它们已经全是"注入一个可调用工厂"的形式，改造成本低）。
- 再做**仓储接口收敛**：把 `api/admin.py`、`api/office.py`、`api/observability.py` 的裸 SQL 移到对应 `*_repository`。
- **验证**：压测前后对比 PG `pg_stat_activity` 连接数与 P99；`grep -rn "AsyncConnection.connect" agent_platform/` 收敛到 1 处。
- **风险**：低-中。池参数（min/max/超时）需要与 `WEB_CONCURRENCY`、PG `max_connections` 对齐，建议 max = `PG_max_connections * 0.6 / (replicas * WEB_CONCURRENCY)`。

### 明确"不建议现在动"的

| 不建议 | 原因 |
|---|---|
| **给全库加 RLS** | 135 个迁移、上百张表，且现有代码大量以"单 DSN 超级角色"连接；RLS 需要配套 per-tenant role 或 `SET LOCAL app.tenant_id`，属于跨库改造。先补"越权回归测试"性价比更高。 |
| **拆分 `production.py`（1,203 行）** | 它是唯一把 60+ 依赖串起来的地方，拆错会导致大面积不可用。等第 2 步 Ports 落地后再拆，那时拆分只是搬运。 |
| **删除任何 B 类"未装配能力库"** | 它们带着测试、设计正确、是未来接线的现成资产。删除的收益只是文件数变少，代价是不可逆。 |
| **前端重构（`components/` 26 个 tsx 里含 5 个 `*Page`，`features/` 28 个目录，`pages/` 只有 1 个）** | 现状能用，且有 `foundation-contract.test.ts` 守着设计 token 与路由契约。等后端契约稳定后再统一，否则会两边一起动。 |
| **把 `deploy/local_runtime.py` 的执行图直接搬到 `runtime/`** | 应该做，但不能在第 0 步之前做。先让网关接线（第 0 步）在现有位置验证通过，搬迁时才不会同时改"位置"和"行为"两个变量。 |

---

## 5. 验证方式与实际结果

### 已执行（可复现）

| 验证 | 命令 | 结果 |
|---|---|---|
| 代码规模 | `find agent_platform -name "*.py" \| wc -l` | 365 文件 / 80,499 行 |
| 依赖关系 | AST 静态分析脚本（自建，解析所有 `Import`/`ImportFrom`，解析相对导入） | 文件级 **SCC = 0**（无 import 环）；包级双向依赖 11 组 |
| 孤儿模块 | AST 反向引用统计（区分非测试/测试引用） | 104 文件 / 22,222 行无生产引用；28 个零引用 |
| 组合根参数 | AST 解析 `create_platform_app` 签名 | 104 个 kw-only 参数，93 个 `Any` |
| 连接池 | `grep -rn "psycopg_pool\|ConnectionPool"` | **0 命中**；`AsyncConnection.connect` 21 处 |
| RLS | `grep -rl "ROW LEVEL SECURITY" agent_platform/storage/postgres/` | **0** |
| 路由装配 | 正则比对 `def create_*_router` 与 `create_*_router(` 调用 | 定义 44 / 装配 34 / 未装配 14 |
| legacy 测试 | `python3 -m unittest tests.<name>` ×12 | 11 个 `FAILED (errors=1)`，`test_contract` 跳过 |
| 门禁范围 | 阅读 `.github/workflows/ci.yml:163-184` | `test` job 用 `unittest discover -s tests -t .`，会撞上上述错误 |

### 未执行（沙箱限制，如实说明）

- **未安装 `fastapi`**（`python3 -c "import fastapi"` → ModuleNotFoundError），因此**无法启动 `deploy.local_app:app`**，无法做真实请求链路验证。
- **未安装 `pytest`**，只能用 `unittest` 做局部收集验证。
- **无 `docker`**，无法起 `deploy/compose.yaml` 的 PG/Redis/MinIO，`platform_outbox` 的租约、Redis Streams 消费组、SSE 都无法实测。
- 因此：§2 中所有"闭环/断裂"的判断基于**代码路径可静态追踪**（构造点、调用点、SQL 表读写点），不基于运行时观测。第 0-4 步的"验证"一节给出了真正落地时该跑的测试，那些必须在有 Compose 的环境执行。

### 建议补的回归测试（改造前先写，作为安全网）

1. **工具白名单**：模型返回 `tool_ids` 之外的工具名 → 必须拒绝（当前无此测试，因为当前行为是执行）。
2. **审批消费**：未审批的工具调用 → 拒绝；审批后一次性消费，重放 → 拒绝。
3. **事件消费**：`memory.extraction.requested` 必须有 consumer group 且 lag 收敛。
4. **租户越权**：对每个 `GET /api/platform/v1/*` 用跨租户 ID 访问 → 必须 404/403（当前依赖各处手写 `WHERE tenant_id`，值得系统性覆盖）。

---

## 附：一页依赖图（包级，箭头=非测试 import）

```
                        ┌───────────────┐
                        │  contracts.py │  (纯 stdlib 内核)
                        └───────┬───────┘
        ┌───────────┬───────────┼───────────┬───────────┐
        ▼           ▼           ▼           ▼           ▼
   blackboard   workflows    runtime      models     observability
        │           │           ▲            │            ▲
        │           └───────────┤            └────────────┘
        ▼                       │
   events(redis/outbox) ◄───────┘
        ▲
        │ (api/app.py 装配 104 个依赖)
   ┌────┴─────┐        ┌──────────────┐        ┌──────────────┐
   │   api/   │──43───►│  identity/   │        │   quotas/    │
   └────┬─────┘        └──────────────┘        └──────┬───────┘
        │                                             │
        │  (production.py 组装)                        │ quotas→runtime（反向）
        ▼                                             ▼
   deploy/local_runtime.py  ──── 执行图 + 工具直连 ────► tools/gateway.py
        （平台边界外）                                  （生产未构造）
```
