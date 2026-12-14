# Agent-pingtai 后端评审（2026-12-15）

> 范围：`agent_platform/`（365 文件 / 80,499 行）、`deploy/`、`scripts/`、迁移与测试。
> 本次只读审查：未改代码、未提交、未切换分支。唯一新增是这份未跟踪的报告文件。
> 沙箱限制：无 docker，未安装 fastapi/psycopg/redis/langgraph，PostgreSQL/Redis 不可用，因此所有涉及数据库的结论均为静态阅读 + 纯标准库测试实测。

---

## 结论先行

1. **架构与治理设计是"真的"，但接缝处有真漏洞。** 出站 Outbox、租约/栅栏（lease_token）、审批动作哈希、审计表 append-only 触发器、RBAC 的租户过滤都是实打实实现的；但**工具执行在本地/生产组合里绕过了 `SupervisedToolGateway`**（[local_runtime.py#L849-L864](file:///workspace/Agent-pingtai-4gm19yxv/deploy/local_runtime.py#L849-L864)），因此"审批 + 风险策略 + 幂等 + 审计"这条链路对 Agent 的实际工具调用**不生效**，只有接口名义。
2. **"从零跑起来"目前跑不起来**，且不是缺一两个依赖的问题，是三处配置契约互相打架：`.env` 根本没被加载、`ALLOWED_ORIGINS` 在两层校验里规则相反、DSN 有 3 套环境变量写法（[详见证 1.1/1.2/1.3](#1-可运行性)）。
3. **迁移体系是当前最大的隐性风险**：135 个 SQL、26 组编号重复、0 个 `.sha256` 校验文件，而"迁移校验器"从未接入 CI，单独跑必然 `valid:false`（实测）。空库能否一次跑通，目前没有任何自动化证据。
4. **性能红线：全仓没有连接池。** `requirements-platform.txt` 声明了 `psycopg[binary,pool]`，但 137 处调用点每次 `AsyncConnection.connect()` 新建 TCP 连接；一次"列出 100 个会话文件"最坏要开 200+ 次连接（[sessions.py#L162-L172](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/api/sessions.py#L162-L172) 逐条 `authorize`，而 `authorize` 每次新建连接）。
5. **质量门禁名义存在、实际失效**：`ruff` 实测在 `agent_platform/` 有 7 处违规（含 `production.py` 的 I001）；`pyproject.toml` 显式 `ignore = ["E501","E701","E702"]` 并注明"全量代码统一采用单行紧凑写法"；`runtime/` 用 1 空格缩进；一个 `unittest` 测试文件被放在生产包里。

---

## 1. 可运行性

目标路径：`pip install -r requirements-platform.txt` → `python -m uvicorn deploy.local_app:app`。当前这条路径**在第 1 步之后、导入阶段就会失败**。

### 1.1 `.env` 不会被任何代码读取（阻断级）

- 仓库没有任何 dotenv 依赖或 `load_dotenv()` 调用（全仓 grep `dotenv` 只命中 `scripts/release_upgrade.sh:14` 的注释）。
- `.env` 只被 `docker compose --env-file` 消费（[start.sh#L17-L19](file:///workspace/Agent-pingtai-4gm19yxv/start.sh#L17-L19)），而 `start.sh` 明确"不启动 API 或 Worker"。
- `local_app` 直接 `os.environ.get(...)`（[local_app.py#L12-L21](file:///workspace/Agent-pingtai-4gm19yxv/deploy/local_app.py#L12-L21)），`load_production_settings` 也只看 `os.environ`（[production_config.py#L109-L136](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/production_config.py#L109-L136)）。
- 结果：照 README/惯例 `cp .env.example .env` 后直接 uvicorn，会抛 `missing required configuration: AGENT_PLATFORM_DSN or DATABASE_URL, or POSTGRES_HOST/POSTGRES_DB/POSTGRES_USER`。

### 1.2 `ALLOWED_ORIGINS` 两层校验规则相反（阻断级）

- `.env.example:40` 给的是 `ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000`。
- 第一层 `production_config.load_production_settings` **显式放行 localhost/http**（[production_config.py#L164-L181](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/production_config.py#L164-L181)）。
- 第二层 `create_platform_app` **只接受 https**（[app.py#L208-L222](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/api/app.py#L208-L222)），且 `production.py:939` 原样透传 `configured.allowed_origins`。
- 结果：按样例配置，应用在 import 期抛 `allowed_origins must contain exact HTTPS origins only`。本地开发想用 `http://localhost:3000` 必须绕过 `.env.example` 的默认值，而文档没有写。

### 1.3 DSN 有 3 套写法，样例只覆盖其中 1 套（功能级）

| 位置 | 读取的变量 |
|---|---|
| [production_config.py#L115-L136](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/production_config.py#L115-L136) | `AGENT_PLATFORM_DSN` → `DATABASE_URL` → `POSTGRES_HOST/DB/USER/PASSWORD` |
| [registry_tools.py#L22-L28](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/tools/registry_tools.py#L22-L28) | `FDE_DATABASE_URL` → `DATABASE_URL`，**都没有就抛 RuntimeError** |
| [sessions.py#L147](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/api/sessions.py#L147) | 只读 `DATABASE_URL`，取不到就静默跳过 |

- `.env.example` 里既没有 `AGENT_PLATFORM_DSN` 也没有 `DATABASE_URL`；`deploy/production.compose.yaml` 的 `platform-api`（第 16–31 行）也只注入 `POSTGRES_*`。
- 后果 1：所有 Agent 工具调用都会走到 `_dsn()` 抛错，再被 `_run_tool_handler` 吞成 `{"error": ...}` 回给模型（[local_runtime.py#L538-L543](file:///workspace/Agent-pingtai-4gm19yxv/deploy/local_runtime.py#L538-L543)）——表现为"模型答非所问"，很难定位。
- 后果 2：会话文件列表的 `agent_id` 永远为空（[sessions.py#L158-L159](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/api/sessions.py#L158-L159)），因为异常被 `pass`。

### 1.4 换机即坏（配置级）

- 对象存储默认路径硬编码 macOS 用户目录：`/Users/longyi/.fde-local-data/files`（[local_app.py#L12-L14](file:///workspace/Agent-pingtai-4gm19yxv/deploy/local_app.py#L12-L14)），与 `.env.example:43` 的 `.local-data/files` 不一致。
- 租户默认值不一致：代码默认 `"fde"`（[local_app.py#L20](file:///workspace/Agent-pingtai-4gm19yxv/deploy/local_app.py#L20)、[production.py#L454](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/production.py#L454)），样例写 `LOCAL_TENANT_ID=local`。若 bootstrap 建的是 `local` 而运行时取到 `fde`，本地 owner 校验直接 `RuntimeError("local owner is not active member")`。
- 心跳写死租户 `'fde'` 并插入一条假 run 当心跳（[postgres_lifecycle.py#L508-L521](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/runtime/postgres_lifecycle.py#L508-L521)）：换租户即污染数据 + 监控失真。
- 模型/OCR 走 `ollama` 二进制探测，写死 `/usr/local/bin`、`/opt/homebrew/bin`（[ollama.py#L98-L103](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/knowledge/ollama.py#L98-L103)）。

### 1.5 文档与仓库漂移（会直接带错路）

- `README.md` 仍是旧系统说明：`python3 agency.py init`、`Python 3.8+`；实际 `pyproject.toml:5` 要求 `>=3.11`，根目录已无 `agency.py`。
- `docs/quotas/...`、`docs/observability/...` 引用的 `scripts/check_migrations.sh` **不存在**（`ls` 失败）。
- `pyproject.toml` 的 entry point 需要 `pip install -e .` 才注册，否则 `production.py:1188-L1199` 依赖"回退 import deploy.local_runtime"这条隐式路径。

### 1.6 从零跑起来的完整清单（当前缺口）

1. Python ≥3.11（README 写 3.8+，会踩类型语法）。
2. PostgreSQL 16 + pgvector、Redis 7（`start.sh` 需要 docker；本沙箱无 docker）。
3. **手工执行 135 个迁移**：`scripts/migrate_postgres.sh` 依赖宿主 `psql`、`sha256sum`、`awk`（[migrate_postgres.sh#L7-L9](file:///workspace/Agent-pingtai-4gm19yxv/scripts/migrate_postgres.sh#L7-L9)）；应用启动时**不做任何自动迁移**（全仓无启动期 migration 调用）。
4. 首个租户/owner：`python -m agent_platform.identity.bootstrap`，需 `AGENT_PLATFORM_DSN/AGENT_PLATFORM_TENANT_ID/AGENT_PLATFORM_OWNER_EMAIL`，密码用 `getpass` 交互读取（[bootstrap.py#L139-L140](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/identity/bootstrap.py#L139-L140)）——**无 TTY 的 CI 里不可用**。
5. 环境变量手工 `export`（见 1.1）；`ALLOWED_ORIGINS` 改 https 或改代码（见 1.2）；补 `DATABASE_URL`（见 1.3）。
6. 模型能力：`SENSENOVA_API_KEY(S)` 或 `OPENAI_*`；知识检索另需本地 bge-m3（Ollama），否则 RAG playground / 入库不可用。
7. 前端：`agent_platform/web/static/` 已有构建产物（`index.html`+`assets`），`frontend/dist` 不存在——改前端后必须手动把产物放进 `agent_platform/web/static`，否则 [web/app.py#L11-L15](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/web/app.py#L11-L15) 返回 503。

---

## 2. 代码质量问题清单（按严重度）

### S1 — 治理链路被旁路 / 审计可丢

| # | 问题 | 证据 | 影响 |
|---|---|---|---|
| S1-1 | Agent 工具调用**不经** `SupervisedToolGateway`，直接调 handler | [local_runtime.py#L853-L864](file:///workspace/Agent-pingtai-4gm19yxv/deploy/local_runtime.py#L853-L864)（`REGISTRY_TOOL_HANDLERS.get(tool_name)` 后直接 `await _run_tool_handler(...)`）；而 `RunRegistryRuntime.tools` 构造后未被使用（[registry_runtime.py#L189-L223](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/runtime/registry_runtime.py#L189-L223)） | 风险分级、审批消费（`gateway.py:314`）、工具幂等、失败审计全部跳过 |
| S1-2 | 工具审计"尽力而为"，异常直接吞 | [registry_tools.py#L40-L69](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/tools/registry_tools.py#L40-L69)（`except Exception: pass  # audit 失败不能影响工具结果`） | 与网关路径的"审计失败即拒绝执行"（[outbox.py#L218-L230](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/events/outbox.py#L218-L230)）语义相反，审计不可作为证据 |
| S1-3 | 工具异常原文回灌给模型 | [local_runtime.py#L538-L543](file:///workspace/Agent-pingtai-4gm19yxv/deploy/local_runtime.py#L538-L543) | 可能把 DSN/内部表名写进对话与日志 |

### S2 — 正确性/一致性缺陷

| # | 问题 | 证据 | 影响 |
|---|---|---|---|
| S2-1 | `quota_service.cancel_run` 不存在，回退分支永远是死代码 | [runtime_router.py#L742-L749](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/models/runtime_router.py#L742-L749) `hasattr(self.quota_service,"cancel_run")`；`QuotaService` 只有 `release_run`（[service.py#L488-L489](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/quotas/service.py#L488-L489)） | 换候选模型时旧预留不释放，靠 lease 过期兜底，计量偏差 |
| S2-2 | 工具调用审计/副作用测试失败（可复现，非依赖缺失） | `tests.test_issue_15_l2_t29_tool_effect_production_wiring`：`await_count 0 != 2` | 生产接线里审计适配器没被调到 |
| S2-3 | 租约释放的栅栏语义与测试期望不一致 | 实现 `WHERE ... worker_id=%s AND lease_token=%s`（[postgres_lifecycle.py#L500-L506](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/runtime/postgres_lifecycle.py#L500-L506)）vs 测试期望末两位 `(12,12)`（[test_issue_889...py#L84-L92](file:///workspace/Agent-pingtai-4gm19yxv/tests/test_issue_889_l3_t39_fencing_token.py#L84-L92)） | 二者必有一错；栅栏 token 是防重复执行的核心，必须定死契约 |
| S2-4 | `reserve()` 每次先无条件"释放同 run+scope 的 active 预留" | [quotas/postgres.py#L84-L106](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/quotas/postgres.py#L84-L106) | 同一 run 并发两次模型调用会互相顶掉预留，配额可被绕过 |
| S2-5 | `heartbeat_reservation` 在 store 不支持时静默 `return True` | [service.py#L490-L497](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/quotas/service.py#L490-L497)、[#L516-L518](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/quotas/service.py#L516-L518) | 长任务预留静默过期，难以察觉 |

### S3 — 性能/资源

| # | 问题 | 证据 | 影响 |
|---|---|---|---|
| S3-1 | **无连接池**，137 处 `connection_factory()` 每次新建连接 | 工厂实现 [production.py#L124-L135](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/production.py#L124-L135)；`AsyncConnectionPool` 全仓 0 命中；`requirements-platform.txt` 却声明 `psycopg[binary,pool]` | 每请求多次 TCP+认证；Outbox 每发 1 条事件 3 个连接（claim/mark/audit） |
| S3-2 | 列表接口 N+1 + 每条一次新连接 | [sessions.py#L162-L172](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/api/sessions.py#L162-L172) 逐资产 `authorize`，`has_permission` 每次新连接（[identity/postgres.py#L343-L345](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/identity/postgres.py#L343-L345)） | 100 个文件 = 100+ 次连接，p95 直接塌 |
| S3-3 | async 路由里用同步 psycopg | [sessions.py#L146-L157](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/api/sessions.py#L146-L157) `with psycopg.connect(dsn)` | 阻塞事件循环，单实例吞吐被一条查询拖住 |
| S3-4 | 5 轮 function-call 循环 + 每轮 120s 硬超时 | [local_runtime.py#L703-L719](file:///workspace/Agent-pingtai-4gm19yxv/deploy/local_runtime.py#L703-L719) | 单 run 最坏 10 分钟；worker 的批次超时只是"放弃"，不保证取消上游 |
| S3-5 | 拉起的 `ollama serve` 进程永不跟踪/回收 | [ollama.py#L104-L118](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/knowledge/ollama.py#L104-L118)（`start_new_session=True`，无 pid 记录） | 反复重启后残留进程 |
| S3-6 | 后台任务不持有引用（异常静默丢失） | [feishu/listener.py#L432](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/feishu/listener.py#L432)、[#L598-L604](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/feishu/listener.py#L598-L604)、[delegation.py#L251](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/runtime/delegation.py#L251) | 子任务失败无日志、无重试 |

### S4 — 异常处理与可维护性

- 裸 `except:` = 0（这点是好的）；`except Exception` 共 **342** 处，其中约 48 处紧接 `pass`/`continue`。典型：
  - [workbench_tasks.py#L1151-L1152](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/runtime/workbench_tasks.py#L1151-L1152)：batch 超时后释放租约失败被吞 → run 永远卡 `running`。
  - [workbench_tasks.py#L1187-L1188](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/runtime/workbench_tasks.py#L1187-L1188)：worker 心跳写库失败完全静默。
  - [api/workbench.py#L424](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/api/workbench.py#L424)、`#L585`、`#L605`：监控/统计接口把解析失败吞掉，面板显示 0 而非报错。
  - [feishu/listener.py#L441](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/feishu/listener.py#L441)：任务查询失败直接 `continue`。
- 调试痕迹直接写 stdout：`traceback.print_exc(file=stderr)`（[workbench_tasks.py#L1098-L1100](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/runtime/workbench_tasks.py#L1098-L1100)）。
- **重复实现**：`def _principal` 在 `api/*.py` 里 6 份；DSN 3 套（1.3）；审计 2 套语义相反的写入路径（S1-1/S1-2）；配额 2 套并列模型（见 4.4）；`deploy/local_runtime.py` 1024 行单文件把"图工厂 + DB 查询 + 计费 + 兜底文案"全塞在一起，并内联查库（[#L649-L664](file:///workspace/Agent-pingtai-4gm19yxv/deploy/local_runtime.py#L649-L664)）。
- 风格债被"制度化"：`pyproject.toml:206-L212` 明确 `ignore = ["E501","E701","E702"]` 并注释"全量代码统一采用单行紧凑写法"；`runtime/lifecycle.py:20-L30` 用 1 空格缩进 + 一行多语句。ruff 实测（0.6.9）仍有 **7 处**违规：`api/knowledge_memory.py:91`（I001+F401）、`knowledge/postgres_repository.py:2`、`memory/__init__.py:3`、`production.py:6`、`runtime/workbench_tasks.py:7`、`models/test_model_adapter_timeout_retry.py:1`（I001）。
- **测试文件混进生产包**：`agent_platform/models/test_model_adapter_timeout_retry.py` 是 `unittest.TestCase`，会随镜像发布。

---

## 3. 数据与并发风险

### 3.1 迁移现状（高风险）

- 135 个 SQL，**26 组编号重复**（如 `041` 三份、`077` 三份、`044` 四份）。执行顺序由 `glob` 字典序决定（[migrate_postgres.sh#L26](file:///workspace/Agent-pingtai-4gm19yxv/scripts/migrate_postgres.sh#L26)），同号文件之间没有语义顺序保证。
- `platform_schema_migrations` 只记"文件名 + sha256 + 时间"，**没有版本号/依赖图**；`scripts/validate_migrations.py` 要求每个 SQL 有 `.sha256` 伴生文件（[#L49-L57](file:///workspace/Agent-pingtai-4gm19yxv/scripts/validate_migrations.py#L49-L57)），实际 **0 个**。
- 实测：`python3 scripts/validate_migrations.py` → `"valid": false`，135 条 `missing_checksum` + 26 条 `duplicate_number`。
- 该脚本**没有被 CI 或发布闸门引用**（全仓仅 `tests/test_validate_migrations.py` 调用），所以"校验"从未真正生效；`release_gate.py` 只校验一份 JSON 里的 `migration.preflight_passed` 字段（[#L151-L158](file:///workspace/Agent-pingtai-4gm19yxv/scripts/release_gate.py#L151-L158)）——即"自证已通过"。
- `scripts/migrate_postgres.sh` 先检查 `psql/sha256sum/awk` 再校验文件名（[#L7-L9](file:///workspace/Agent-pingtai-4gm19yxv/scripts/migrate_postgres.sh#L7-L9) vs 循环内校验 `#L28-L32`），无 `psql` 的机器上报错码与语义都不对：`tests/test_postgres_migration_script.py:90` 期望 2，实际 1（实测失败）。
- 好消息：runner 用 `pg_advisory_lock(731942018)` 串行化（[#L17-L22](file:///workspace/Agent-pingtai-4gm19yxv/scripts/migrate_postgres.sh#L17-L22)）、checksum 变更即 `\quit 3`（[#L63-L81](file:///workspace/Agent-pingtai-4gm19yxv/scripts/migrate_postgres.sh#L63-L81)），DDL 与 ledger 同事务。这块设计正确。

### 3.2 事务边界与 Outbox（这块做得对）

- 领域写入与 outbox 入队**同连接同事务**：黑板事件（[blackboard/postgres_repository.py#L111-L126](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/blackboard/postgres_repository.py#L111-L126)）、Run 终态→记忆抽取（[postgres_lifecycle.py#L335-L352](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/runtime/postgres_lifecycle.py#L335-L352)）。这是正确的 transactional outbox。
- 投递端：`FOR UPDATE SKIP LOCKED` + `lease_until` + `attempts/max_attempts` + 指数退避 + `dead_lettered_at`（[events/outbox.py#L56-L100](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/events/outbox.py#L56-L100)、[#L173-L192](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/events/outbox.py#L173-L192)）；发布前先写审计、审计失败则不发布（[#L218-L230](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/events/outbox.py#L218-L230)）；发布成功但 mark 失败时明确"允许重复、消费端按 event_id 去重"（[#L252-L279](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/events/outbox.py#L252-L279)）。属于 at-least-once 的正确姿势。
- Redis Streams：`publish` 刻意不 `MAXLEN`（避免裁掉 PEL），`trim_acknowledged` 只按"最早就绪 pending"裁剪、无消费组则不裁（[redis_streams.py#L47-L51](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/events/redis_streams.py#L47-L51)、[#L200-L241](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/events/redis_streams.py#L200-L241)），DLQ 复制+ACK 用事务管道，replay 用 Lua 保证一次（[#L124-L193](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/events/redis_streams.py#L124-L193)）。

**但**：`trim_acknowledged` 没有任何 worker 定时调用，只有 API/运维入口；默认无上限的 stream 会随运行时间线性增长（Redis 内存是硬成本，且 `maxmemory-policy` 未在 compose 里锁定）。这是"实现正确、运营缺位"。

### 3.3 锁与幂等

- 注册表版本写入用 `pg_advisory_xact_lock(hashtextextended(tenant:kind:item))` + `expected_latest` 乐观校验（[control_plane/postgres.py#L96-L122](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/control_plane/postgres.py#L96-L122)）——正确。
- Run 领取用 `lease_token` 递增栅栏，worker 侧用 `ContextVar` 传递（[lifecycle.py#L16-L28](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/runtime/lifecycle.py#L16-L28)）；但 `release_lease` 与测试契约不一致（S2-3）。
- 配额并发槽：`reserve_concurrency` + `reservation_lease` 心跳 + `slot()` finally 释放（[quotas/concurrency.py#L38-L54](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/quotas/concurrency.py#L38-L54)）可用；`finally: await self.release()` 在 DB 抖动时会覆盖原始异常。
- 幂等：`platform_webhook_deliveries` 用 `(tenant,subscription,event_id)` 唯一键 + `ON CONFLICT DO NOTHING`（[events/webhooks.py#L338-L357](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/events/webhooks.py#L338-L357)）；公开 API 幂等见 `api/public_contract.py` 与 `078_api_idempotency.sql`，但**仅公共 API 挂载**，工作台/控制面路由不共享该机制。

### 3.4 并发下的数据正确性缺口

- S2-4 的 `reserve()` 先释放同 run+scope 的 active 预留，是并发安全洞（同 run 双请求可互相顶掉）。
- 工作台 worker 的 batch 硬超时后只"释放租约+写失败"，不取消仍在执行的协程（[workbench_tasks.py#L1134-L1153](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/runtime/workbench_tasks.py#L1134-L1153)）：超时后任务仍可能继续写库，与"已标记失败"打架。
- `tick_worker_heartbeat` 用 `status='succeeded'` 的假 run 做心跳（3.1/1.4），与真实 run 混在一张表，统计口径被污染。

---

## 4. 治理链路是否真的落地

### 4.1 身份与多租户：**真落地**（有 1 个后门）

- 中间件做 Bearer/Cookie 认证、CSRF 双提交校验、Origin 白名单、登录限流（[identity/http.py#L241-L389](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/identity/http.py#L241-L389)），受保护路径统一 401（`#L378-L381`）。
- RBAC 的 SQL 把租户、成员状态、租户状态、用户状态、team 展开、org→project 继承全部写进同一条 `EXISTS`（[identity/postgres.py#L343-L391](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/identity/postgres.py#L343-L391)）——不是名义检查。
- 仓库层用"构造时绑定 tenant_id + 每次调用校验"（[control_plane/postgres.py#L44-L62](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/control_plane/postgres.py#L44-L62)），SQL 全部带 `tenant_id=%s`。
- **后门**：[identity/service.py#L82-L85](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/identity/service.py#L82-L85) 只要 `principal.user_id == "anon"` 就直接 `return`，跳过全部 RBAC。当前仅无认证模式会种这个 principal（[http.py#L312-L327](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/identity/http.py#L312-L327)），但判据是**字符串而不是开关**，任何构造 `Principal(user_id="anon")` 的新代码都会静默获得超管权限。建议改成显式的 `auth_enabled` 判定。
- 另一处：`validate_production_security_config` 只在变量**存在**时校验（[production_config.py#L65-L106](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/production_config.py#L65-L106)），`AUTH_ENABLED` 缺失时不报错；`.env.example` 也没写，靠"identity 非空即开启"的隐式默认（[app.py#L187-L201](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/api/app.py#L187-L201)）。

### 4.2 审批：**框架完备，运行路径未接入**

- 审批服务本身严格：仅高危可申请、TTL≤24h、动作参数哈希绑定、过期/跨 run/参数变更一律 fail-closed（[approval/service.py#L49-L120](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/approval/service.py#L49-L120)）。
- 网关也严格：资源由服务端 resolver 推导、角色校验、审批一次性消费、审计写失败即拒绝（[tools/gateway.py#L92-L235](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/tools/gateway.py#L92-L235)、`#L314`）。
- **但 Run 的实际工具调用没走网关**（S1-1），所以"高危工具必须审批"在 `deploy.local_runtime` 这条组合里不成立。`api/approvals.py` 只是管理面。

### 4.3 审计：**不可篡改是真的，完整性有洞**

- `platform_tool_audit` / `platform_identity_audit` 有 BEFORE UPDATE/DELETE/TRUNCATE 触发器 + `REVOKE`（[011_audit_append_only.sql#L1-L40](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/storage/postgres/011_audit_append_only.sql#L1-L40)）。
- 写入端有输入校验与脱敏（[security/audit.py#L29-L75](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/security/audit.py#L29-L75)），并提供"业务事务内写审计"的 `record_on_connection`。
- 洞在**覆盖不全 + 可丢**：工具审计走的是 fire-and-forget 的另一条路（S1-2），且被绕过的网关才是唯一"审计失败即拒绝"的路径。

### 4.4 配额：**强制是真的，但配置有两个平行世界**

- 强制点在模型路由：预留→调用→结算，估算失败/拒绝都有审计与指标（[runtime_router.py#L535-L600](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/models/runtime_router.py#L535-L600)）；未配置预算时落 `SAFE_DEFAULT_BUDGETS` 并持久化（[service.py#L313-L378](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/quotas/service.py#L313-L378)）——不是名义。
- **裂痕**：管理面配置的是 `platform_quota_policies`（`QuotaPolicyService`），其 `configure()` 只写策略 + 审计，**从不写 `platform_quota_budgets`**（[quotas/policies.py#L136-L170](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/quotas/policies.py#L136-L170)）；而强制侧只读 budgets（[quotas/postgres.py#L59-L83](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/quotas/postgres.py#L59-L83)）。运营在"配额策略"页把 token 上限从 100 万改成 1000，运行时不会变，仍是 50 万默认值（[service.py#L313-L318](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/quotas/service.py#L313-L318)）。
- 次要：`ensure_default_quota_policies` 在本地模式写死 `tokens: 100000000 / cost 1000`（[production.py#L1148-L1166](file:///workspace/Agent-pingtai-4gm19yxv/agent_platform/production.py#L1148-L1166)），把"宽松兜底"变成默认姿势。

### 4.5 小结表

| 能力 | 代码层面是否强制 | 关键缺口 |
|---|---|---|
| 认证 / CSRF / CORS / 限流 | ✅ | `user_id=="anon"` 字符串后门 |
| 多租户数据隔离 | ✅ | — |
| 高危工具审批 | ⚠️ 仅网关路径 | 运行路径绕过网关 |
| 审计不可篡改 | ✅ | 工具审计可丢、覆盖不全 |
| 配额/成本限制 | ✅ 对 budgets | 策略页与强制源脱钩；预留并发可互顶 |
| 幂等 | ⚠️ 仅公共 API | 控制面路由无统一幂等 |

---

## 5. 最该先修的 3 件事

### P0-1 修通"从零启动"的配置契约

- **改什么**：①`deploy/local_app.py` 读 `.env`（或文档明确 `export`/`set -a` 用法）；②统一 `ALLOWED_ORIGINS` 的单层校验（放宽 `app.py:208-222` 或让 `production_config` 拒收 http）；③统一 DSN 到 `settings.postgres_dsn` 注入，删掉 `registry_tools._dsn()` 与 `sessions.py:147` 的独立读取；④去掉 `/Users/longyi/...` 与 `'fde'` 硬编码。
- **影响面**：所有新机器/新客户环境首次部署；所有 Agent 工具调用（当前会被吞成 error）；会话文件列表元数据；心跳数据污染。
- **验证方式**：临时 PG16+pgvector + Redis 起服务 → (a) 只有 `POSTGRES_*` + `.env` 文件时 `uvicorn deploy.local_app:app` 能起来并 `/health/ready` 通过；(b) 建一个带 `tool_ids` 的 Agent，跑一次 `registry_list_agents`，确认不再出现 `DATABASE_URL not configured`；(c) 断言 `platform_runs` 里没有租户写死为 `fde` 的心跳脏行。

### P0-2 迁移体系复位（重号 + 校验 + 可重复执行）

- **改什么**：①给 26 组重号重新编号或在文件名加稳定后缀并把排序规则写进 runner；②为 135 个 SQL 生成 `.sha256` 伴生文件并把 `scripts/validate_migrations.py` 接入 CI 与 `release_gate.py`；③把 `psql/sha256sum` 的存在性检查移到文件名校验之后，让纯静态校验在没有客户端的机器上也能跑；④在 CI 里加"空库全量迁移 → 二次执行幂等"步骤。
- **影响面**：所有环境升级/回滚；发布闸门可信度；新客户交付（目前空库能否一次跑通没有任何自动化证据）。
- **验证方式**：`python3 scripts/validate_migrations.py` 返回 `"valid": true`；CI 新增该步骤后为绿；`psql` 空库执行 `migrate_postgres.sh` 两次，第二次输出全为 `Already applied` 且表数不变；`tests/test_postgres_migration_script.py` 在无 `psql` 机器上返回 2 而不是 1。

### P0-3 让工具执行回归治理网关

- **改什么**：①`deploy/local_runtime.py:853-L864` 改为通过 `SupervisedToolGateway.call_resolved`（`RunRegistryRuntime.tools` 已经带好 `ToolDefinition`），补齐 `approval_verifier`/`idempotency_store`/`audit_sink` 的装配；②删除 `registry_tools._write_tool_audit` 的 `except Exception: pass`，与网关保持一致（审计失败即拒绝）；③修 `runtime_router.py:742-L749` 的 `cancel_run` 死分支（改用 `release_run`）；④修 `quotas/postgres.py:84-L106` 的无条件释放语义，改为仅在"确认是失败残留"时释放。
- **影响面**：所有 Agent 工具调用（审批、风险分级、幂等、审计）；配额计量准确性；审计能否作为合规证据。
- **验证方式**：新增集成测试——(a) 未带审批的 `high` 风险工具调用返回 403 且 `platform_tool_audit` 有 `denied` 行；(b) 审计 sink 抛错时工具**不执行**；(c) 同一 `call_id` 重复调用只产生一次副作用；(d) 换候选模型后旧预留被释放（`platform_quota_reservations` 无 active 残留）。

---

## 附：本轮实测记录

环境：Python 3.13.5；无 fastapi/psycopg/redis/langgraph；无 docker；未连数据库。

1. **逐文件跑 `python -m unittest tests.<module>`（494 个测试文件，单文件 8s 上限）**
   - 退出码 0：**288**
   - 退出码 1：**198**，其中缺依赖：`fastapi` 83、`pytest` 62、`db` 7、`yaml` 6、`sse_starlette` 5、`jsonschema` 5、`psycopg` 4、`gui` 4……
   - 退出码 5（0 用例，pytest 风格）：6（`test_batch_workbench_ui`、`test_continuous_runtime_drill`、`test_disaster_recovery_evidence`、`test_graph_workbench_ui`、`test_issue_848_l4_t09_evidence_matrix`、`test_production_quota_wiring`）
   - 超时（8s 内不返回）：2 → 单独用 90s 复跑 `test_delegation_task_center_executor`，仍在某个 async 用例上无限 `await`（faulthandler 栈显示停在 `asyncio` 事件循环 select，非 CPU 忙等）。**整批 `unittest discover` 因此 300s 也跑不完。**
2. **非依赖缺失导致的真实失败（需优先复核）**：`test_audit_input_validation`(7)、`test_workbench_task_runtime`(4)、`test_workflow_definition_compiler`(5)、`test_issue_27_a_27_01_credential_acceptance`(4)、`test_knowledge_embedding`(3)、`test_issue_15_l2_t29_tool_effect_production_wiring`(1)、`test_issue_889_l3_t39_fencing_token`(1)、`test_credential_audit_atomicity`(1)、`test_postgres_migration_script`(1)。
3. **`python3 scripts/validate_migrations.py`**：`valid: false`，`migration_count: 135`，`verified_checksum_count: 0`，26 组 `duplicate_number`。
4. **`uv tool run ruff@0.6.9 check agent_platform scripts`**：7 处错误（6×I001 导入排序 + 1×F401 未使用导入），文件见 §2 S4。
5. **依赖声明比对**（AST 扫描 `agent_platform/**/*.py` 顶层 import）：`asyncpg`、`starlette`、`tiktoken`、`reportlab`、`pymysql`、`strands`、`deepseek_harness`、`lark_oapi`、`langchain_core` 未在 `requirements-platform.txt` 声明；逐一核查均为**函数内惰性导入或 try/except 兜底**（可接受），但缺少"可选依赖清单 → 功能降级矩阵"的文档，排障成本高。

**没跑到的部分**：所有需要 PostgreSQL/Redis/MinIO 的集成路径（迁移、Outbox→Streams、配额预留、审批消费、租约栅栏）、FastAPI 路由层（缺 fastapi）、前端构建与挂载。
**补齐办法**：`pip install -r requirements-platform.txt` + docker 起 `deploy/compose.yaml` + `psql` 执行 `scripts/migrate_postgres.sh`，再跑 `python -m unittest discover -s tests -t .`；本沙箱无 docker，故未执行。
