# Agent-pingtai 测试评审（2026-12-15）

> 评审范围：`tests/`（494 个测试文件）、`scripts/` 校验脚本、`.github/workflows/`、`frontend/` 门禁。
> 评审方式：只读审查 + 在本沙箱实跑（Python 3.13.5，无 fastapi/psycopg/redis/langgraph/docker）。未改动任何被测代码，未提交 commit。

---

## 结论先行

1. **门禁现在是红的，不是"绿得不全"。** CI 主作业 `python -m unittest discover -s tests -t . -q`（`.github/workflows/ci.yml:184`）在当前代码上必然失败：11 个 legacy 文件 import 直接报错（另有 1 个假绿，见 1.1）；即便把 legacy 全部排除，`tests.test_audit_input_validation` 这种零外部依赖的用例也有 7 个断言失败。前端同样全红：`pnpm test` 8 个用例失败、`pnpm typecheck` 13 个错误、`pnpm lint` 14 个错误。

2. **测试基数比已知口径大。** 实际是 494 个测试文件、约 2930 个用例方法（1262 同步类用例 + 1573 异步类用例 + 95 个模块级函数用例）。按实测导入分类：**318 可导入 / 165 需可选依赖 / 11 legacy 硬失败 + 1 个 legacy 假绿**；此外还有 10 个文件引用别的已删模块，**真正失效的是 22 个文件，不是 11 个**。

3. **本沙箱实跑结果**（档 A，纯标准库）：318 个可导入文件中 **288 绿 / 28 红 / 2 挂起**，累计执行 1819 个用例、跳过 170 个。但 288 个"绿"里有 **34 个文件是整文件跳过、零断言**，真正验证过东西的只有 254 个文件。

4. **存在两套互相矛盾的"假绿"机制。** 一是 38 个文件写着 `pytestmark = pytest.mark.skipif(True, reason="Dependencies not present in this repo refactor")`，共 **247 个用例被永久禁用**；而这个标记在 CI 用的 unittest runner 下**根本不生效**，所以本地"跳过"、CI"照跑"，两端语义相反。二是 17 个纯 pytest 风格文件（95 个模块级用例）在 `unittest discover` 下被**静默忽略**，CI 从未执行过它们，也不报错。

5. **最危险的缺口不在用例数量，在位置。** `agent_platform/scheduling`（1252 行，已接进 `production.py` 与 `api/scheduler.py`）和 `agent_platform/feishu/listener.py`（652 行，飞书入站常驻进程）**零用例**；而后者正是被删掉的 legacy `feishu_commands`（34 个用例）的接替者——能力迁移了，用例没跟着迁移。

6. **迁移治理是自证不成立。** `scripts/validate_migrations.py` 的用例只用临时目录造假数据，从未对真实迁移目录跑过（也没接入任何 workflow）。我手工对 `agent_platform/storage/postgres` 实跑：**135 个迁移 → `valid=False`，26 个重复编号 + 135 个缺 checksum，共 161 个问题**。

7. **修复顺序建议**：先让门禁"可信"（删/改 22 个失效文件、修前端三档、解迁移编号冲突），再补 scheduling/feishu 与安全网关用例，最后收敛 runner 与跳过机制。

---

## 1. 测试现状盘点

### 1.1 分类口径

分类依据是"实际能否 import"（`python -c "import tests.xxx"`），不是静态扫 import 语句——两者差异主要来自 `agency/` 目录仍在（只剩 `config.json`、`plans/`、`policies/` 等数据），它成了一个**空命名空间包**，`import agency` 成功但所有属性都不存在。

| 分类 | 文件数 | 用例方法 | 说明 | 本沙箱 |
|---|---:|---:|---|---|
| A 可导入、零第三方依赖 | 317 | 1817 | 纯标准库 unittest | 直接可跑 |
| B 已失效但"能导入"（假绿） | 1 | 2 | `tests/test_contract.py`，`agency` 成命名空间包，2 个用例被 `skipUnless` 永久跳过 | 跑出 `OK (skipped=2)` |
| C 需可选依赖 | 165 | 986 | `fastapi` 81（补齐 pytest 后为 89）、`yaml` 8、`sse_starlette` 3、`httpx` 2、`psycopg` 2、`pytest` 62（未补装时）等 | 不能跑 |
| D 已失效（引用已删本地模块） | 11 | 125 | `db` 7、`agency` 3、`boss`/`console`/`conversation` 1 | 不能跑 |
| **合计** | **494** | **2930** | | |

> 口径差异说明：你给的"393 标准库 / 91 需可选依赖 / 11 legacy"应是按"顶层第三方 import 是否缺失"静态统计的；按实际执行导入，`pytest`（62 个文件）与 `jsonschema`（5 个文件）都会被算成"缺依赖"，所以需依赖的一档变多、标准库的一档变少。另外 C 档里还混着 10 个"引用已删模块"的文件（见 1.3），失效总数是 22。

### 1.2 本沙箱实跑（档 A）

```bash
cd /workspace/Agent-pingtai-lrfrvfcr
# 逐个文件跑，避免单文件挂起拖死整轮
python3 -m unittest -q tests.<name>
```

| 指标 | 实测值 |
|---|---|
| 可导入文件 | 318 |
| 全绿文件 | 288（其中 **34 个整文件跳过、零断言**） |
| 失败文件 | 28 |
| 挂起（>45s 未返回） | 2 |
| 累计执行用例 | 1819 |
| 累计跳过 | 170（9.3%） |

**28 个失败按成因分三类**（决定"要不要修"）：

| 成因 | 数量 | 文件 |
|---|---:|---|
| 运行期才发现缺依赖（CI 装了 `requirements-platform.txt`，线上应绿） | 15 | `test_tool_gateway`（17 errors，缺 `jsonschema`）、`test_tool_registry_catalog`、`test_registry_runtime_assembly`、`test_issue_21_c_21_02_security_negative`（12 errors）、`test_issue_21_c_21_02_injection_boundaries`（15 errors）、`test_workflow_definition_compiler`、`test_session_run_persistence`、`test_issue_25_a_25_01_kill_restart_token_accounting`（`sse_starlette`）、`test_model_runtime_router`、`test_tool_skill_persistence`（`psycopg`）、`test_observability`（`prometheus_client`）、`test_gateway_mcp_http`（`mcp`）、`test_issue_614_runtime_composition`、`test_issue_15_l1_t31_dangerous_auth_config`（`fastapi`，子进程里 import）、`test_issue_27_a_27_01_credential_acceptance`（要求事务性审计） |
| runner 不兼容（纯 pytest 风格，`unittest` 报 `NO TESTS RAN`） | 6 | `test_batch_workbench_ui`、`test_continuous_runtime_drill`、`test_disaster_recovery_evidence`、`test_graph_workbench_ui`、`test_issue_848_l4_t09_evidence_matrix`、`test_production_quota_wiring` |
| **零依赖也失败（疑似真缺陷/真漂移）** | 7 | `test_audit_input_validation`（7 断言）、`test_credential_audit_atomicity`、`test_workbench_task_runtime`（4 失败 + `ValueError: lease_token must be a positive integer`）、`test_postgres_migration_script`、`test_issue_889_l3_t39_fencing_token`、`test_knowledge_embedding`、`test_issue_15_l2_t29_tool_effect_production_wiring`（审计调用 0 != 2，需后端确认是否属依赖缺失） |
| 挂起 | 2 | `test_delegation_task_center_executor`、`test_langgraph_run_executor`（内部 `timeout_seconds=10` 且循环多次，无依赖时卡住） |

> 注意：`python -m unittest discover -s tests -t .` 在本沙箱**跑不完**——它没有单用例超时，会卡在上面两个挂起文件上（我实测 10 分钟无进展后终止）。这也解释了为什么本地"跑一跑看看"总是不了了之。

### 1.3 22 个失效文件清单

| 文件 | 引用已删模块 | 用例数 |
|---|---|---:|
| `tests/test_blackboard.py` | `db`、`agency` | 4 |
| `tests/test_concurrency.py` | `db` | 2 |
| `tests/test_erd.py` | `db`、`tools.erd` | 3 |
| `tests/test_feishu_commands.py` | `db`、`feishu_commands` | 34 |
| `tests/test_memory.py` | `db`、`memory` | 4 |
| `tests/test_sync.py` | `db`、`agency` | 10 |
| `tests/test_vectors.py` | `db`、`vectors` | 5 |
| `tests/test_ratelimit.py` | `agency`、`ratelimit` | 13 |
| `tests/test_state.py` | `agency`（35 个用例全靠 `agency.task_state`） | 35 |
| `tests/test_import.py` | `agency` | 4 |
| `tests/test_message_gate.py` | `boss`、`console`、`conversation`、`feishu_commands` | 11 |
| `tests/test_contract.py` | `agency`（假绿，见 1.1 B 类） | 2 |
| `tests/test_gui.py`、`test_gui_actions.py`、`test_gui_night.py`、`test_probe.py` | `gui` | 4 个文件 |
| `tests/test_conversation.py` | `conversation` | 1 个文件 |
| `tests/test_feishu_config.py` | `feishu_bot` | 1 个文件 |
| `tests/test_policy.py` | `policy` | 1 个文件 |
| `tests/test_browser.py` | `browser` | 1 个文件 |
| `tests/test_issue_19_a_19_01_single_writer_mapping.py` | `agent_platform.data_governance.legacy_inventory` | 1 个文件 |
| `tests/test_issue_8_c_8_05.py` | `agent_platform.control_plane.legacy_conversation_adapter` | 1 个文件 |

旁证：`tools/debt_check.py:28` 仍 `import db as dbm`——仓库自带的债务检查工具本身已经跑不起来；`pyproject.toml` 的 ruff `include` 名单里还留着 `tests/test_blackboard.py`、`tests/test_vectors.py`、`tests/test_sync.py`、`tests/test_feishu_config.py` 等死文件。

### 1.4 前端门禁实跑

`frontend/` 依赖可以装上（`pnpm install --frozen-lockfile`，pnpm 9.15.9 由 corepack 解析），但三档门禁当前都不绿：

| 门禁 | 命令 | 结果 |
|---|---|---|
| 单测 | `pnpm test`（vitest） | **6 个文件 / 8 个用例失败**，189 个用例中 181 通过 |
| 类型 | `pnpm typecheck` | **13 个 TS 错误**（`src/App.tsx:31` 未使用的 `Dashboard`、`src/App.tsx:380` `GlobalSearch` 不接受 `authEnabled`、`src/components/Card.tsx:3` `CardProps.title` 与 `HTMLAttributes` 不兼容等） |
| 静态 | `pnpm lint` | **14 个 error**（含 `src/lib/auth/session.test.ts:1` 的 `@ts-nocheck`） |

失败用例里有一条很说明问题：`src/lib/auth/session.test.ts` 直接 `import { skip_parseSessionInfo } from './session'`，而 `src/lib/auth/session.ts` 里根本不存在这个导出——测试与实现被"加前缀禁用"式改残了；`src/acceptance/system-gate.test.ts` 则报"全局搜索/通知/审计/运维页面未注册"，与前一条 `GlobalSearch` 类型错误互相印证，像是**一次未完成的回退**。

---

## 2. 失效原因分析：原本在验什么、有没有被替代、删还是改

判断依据：先看该用例断言的能力在当前 `agent_platform/` 里是否还存在（`grep` 源码 + 看新测试是否覆盖同一行为），再决定删/改。

| 文件（用例数） | 原本验什么 | 现在有没有替代 | 建议 |
|---|---|---|---|
| `test_blackboard.py`（4） | 黑板事件"按日去重"、同事结论注入、唤醒原因 | 有：`tests/test_blackboard_event_replay.py`、`test_blackboard_event_delivery.py`、`test_blackboard_api.py`、`test_blackboard_workflow_replay.py`（后者本沙箱 1 passed） | **删**；只把"按日去重"这一条语义迁到 `test_blackboard_event_replay.py` |
| `test_sync.py`（10） | 事件总线的订阅/时段过滤/去重/死信 | 有：`tests/test_outbox.py`、`test_webhook_dead_letter_replay.py`、`test_alert_*`、`agent_platform/events/` | **删** |
| `test_memory.py`（4） | `wm_session` 槽位写入与错误路径 | 有：`tests/test_memory_boundaries.py`（44 passed）、`test_memory_service.py`、`test_memory_retrieval_versioned.py` | **删** |
| `test_ratelimit.py`（13） | 本地 token 估算 / 限速 / 并发闸门 / 角色偏好 | 有：`tests/test_quotas.py`、`test_quota_fair_admission.py`、`test_quota_admission_bounds.py` | **删** |
| `test_vectors.py`（5） | 向量检索降级路径与错误上抛（`last_status()['degraded']`） | **较弱**：`test_knowledge_retrieval_policy.py`、`test_issue_10_a_10_04_legacy_vectors_strategy.py` 都带 `pytestmark=skipif(True)`，等于没覆盖 | **改**：把"dense 失败降级到 sparse 并暴露原因"重写成 `agent_platform/knowledge` 的降级用例，然后删旧文件 |
| `test_state.py`（35） | `task_state` 纯函数状态判定（已关闭/要素不全/临期/逾期）+ 交付 + 调度 + 审计输出 | 无对应实现（业务已随 legacy 移除；`agent_platform/` 里没有 `task_state`/`wm_session`） | **删**（用例最多，但验的是已不存在的业务） |
| `test_concurrency.py`（2） | SQLite 下两进程同时关任务、同时追加记忆，验证唯一 close 与无丢更新 | 概念上由 PG 租约替代：`tests/test_issue_889_l3_t39_fencing_token.py`（**当前失败**）、`test_workbench_task_runtime.py`（**当前失败**） | **删**；把"同一任务只能被一个 worker 认领"作为一条 PG 集成用例补进 `test_platform_postgres_integration.py` |
| `test_erd.py`（3） | `tools/erd.py` 从 SQLite 生成 Mermaid ERD | 无（`tools/erd.py` 已不存在） | **删** |
| `test_import.py`（4） | 归档导入的原子性与覆盖保护 | 无对应能力 | **删** |
| `test_contract.py`（2） | 真实模型 / 真实飞书单次契约（默认跳过） | 无；且因 `agency` 成命名空间包，**它永远只会输出 `skipped`**，是纯假绿 | **删**（若仍要真模型契约，应改为 `skipUnless(os.environ.get("AGENCY_REAL_TEST"))` + `importlib.util.find_spec("agency")` 双闸门） |
| `test_message_gate.py`（11） | 消息闸门：拍板不截断、期限不丢、客户视图不越权、待确认过期 | 部分有：`tests/test_sessions_project_authorization.py`、`test_admin_api_authorization.py`（均被 `fastapi` 阻塞） | **改**：先把"客户视图不越权"迁成一条 API 授权用例，其余**删** |
| `test_feishu_commands.py`（34） | 飞书指令解析、owner 白名单、执行分支 | **名义上有、实际没有**：`agent_platform/feishu/listener.py`（652 行，支持 `/help`、`/agents`、`/run`、`/task add`、`/sync`）实现了同样的能力，但**全仓 0 个测试引用它** | **改（最高优先）**：把解析/白名单这两组纯函数用例迁到 listener，然后删旧文件 |
| `test_gui*.py`、`test_probe.py`（4 文件） | 本地 GUI 自动化 | 无 `gui` 模块 | **删** |
| `test_conversation.py` / `test_feishu_config.py` / `test_policy.py` / `test_browser.py`（4 文件） | 对话、飞书配置、策略、浏览器 | 对应顶层模块均不存在 | **删** |
| `test_issue_19_a_19_01_single_writer_mapping.py` | 迁移单写者映射 | 引用的 `agent_platform.data_governance.legacy_inventory` 已被删 | **改**：改成对 `agent_platform/storage/postgres` 的"单写者迁移清单"断言，或**删** |
| `test_issue_8_c_8_05.py` | 旧对话适配器行为 | 引用的 `control_plane.legacy_conversation_adapter` 已删 | **删** |

**一句话结论**：12 个 legacy 里只有 **3 个应该"改"**（`test_vectors`、`test_message_gate`、`test_feishu_commands`），其余 9 个**直接删**；另外 10 个其它失效文件中，只有 `test_issue_19_a_19_01_single_writer_mapping.py` 值得改，其余删。合计 **改 4、删 18**。拖着的成本不是"多几个红点"，而是让 `unittest discover` 永远红，所有人都学会忽略结果。

---

## 3. 覆盖缺口

先给一个总量视角（按子包统计"被多少个测试文件直接 import"）：

| 高风险域 | 源码规模 | 直接引用测试文件 | 本沙箱可跑 | 实跑结论 |
|---|---:|---:|---:|---|
| 身份权限 `agent_platform/identity` | 2306 行 / 11 文件 | 71（其中 identity* 8 个） | 4 个 identity* 文件 | `test_identity.py` 14 通过、`test_identity_http.py`/`test_identity_resource_scope.py`/`test_service_identity.py`/`test_identity_audit_contract.py` 绿；但 `test_service_identity_authorization_integration.py` 是**整文件跳过**，`test_identity_api.py` 被 `fastapi` 阻塞且带 `skipif(True)` |
| 多租户隔离（跨域） | — | 含跨租户断言的 126 个文件 | 75 | **约 60% 可在本地自证**（73 绿 / 2 红）；其余 51 个卡在 `fastapi`。广度足够，问题在可证性 |
| Agent 运行时 `agent_platform/runtime` | 8901 行 / 30 文件 | 67 | 45 | 38 绿 / 7 红（其中 2 个是挂起：`test_delegation_task_center_executor`、`test_langgraph_run_executor`） |
| 工具安全网关 `tools/` + `security/` | 3408 + 1939 行 | 27（按 tool/gateway/registry/mcp 关键词） | 20 | 14 绿 / 6 红；**主用例 `test_tool_gateway.py`（17 个）全部因缺 `jsonschema` 报 error**，`test_issue_21_c_21_02_*` 两组安全负向用例（27 个）同样报 error |
| 配额计量 `agent_platform/quotas` | 3528 行 / 17 文件 | 39 | 20 | 19 绿 / 1 红；但名字最对得上的两个都不可用：`test_tenant_quotas.py`（`skipif(True)` + `fastapi`）、`test_production_quota_wiring.py`（pytest 风格，`NO TESTS RAN`） |
| 数据库迁移 | 135 个 `.sql` + `scripts/validate_migrations.py` | 7 | 6 | 5 绿 / 1 红；校验器**从未对真实目录运行** |

### 3.1 真正的"几乎没用例"清单（按风险排序）

1. **调度器 `agent_platform/scheduling`（1252 行，`service.py` + `feishu.py`）→ 0 个测试引用。**
   它已被 `agent_platform/production.py:110-111`、`agent_platform/api/scheduler.py:9` 接入生产，属于"跑起来就没人验"的核心链路。`tests/test_scheduler_api.py` 是 pytest 风格函数用例，在 unittest runner 下零收集。

2. **飞书入站 `agent_platform/feishu/listener.py`（652 行）→ 0 个测试引用。**
   由 `scripts/run_feishu_listener.sh:12` 作为常驻进程拉起；指令解析、owner 白名单、意图匹配全是纯逻辑，**非常适合零依赖测试**，却连一条都没有。

3. **迁移编号治理 → 用例存在但验不到真实资产。**
   对真实目录实跑 `validate_migrations`：`valid=False`，`migration_count=135`、`verified_checksum_count=0`，`issues` 161 条（`duplicate_number` 26 条，例如 `104_ai_value_management.sql` 与 `104_knowledge_embedding_dimensions_1024.sql`、`038_*` 三个文件同号；`missing_checksum` 135 条）。同号意味着**执行顺序不确定**，缺 checksum 意味着**改过的迁移无法被发现**。而 `test_validate_migrations.py` 只在 `tempfile` 里造假数据、`test_postgres_migration_script.py` 也只用假 `psql`，所以这条红线一直没被触发。

4. **`agent_platform/switching`（167 行）→ 0 引用**，且只被自己的 `__init__.py` import（业务代码未使用），属死代码，建议直接删而不是补测试。

5. **安全网关的"缺依赖即失守"**：`test_tool_gateway.py`、`test_tool_registry_catalog.py`、`test_registry_runtime_assembly.py`、`test_issue_21_c_21_02_security_negative.py` 全部把 `jsonschema` 当硬依赖，而它是个纯 Python 包（无编译、无服务）。**一个 `pip install jsonschema` 就能让这 40+ 个安全用例复活**——现在的状态是"安全网关的测试默认跑不了"。

6. **`agent_platform/data_governance/`（2705 行，12 文件）** 的入口用例 `test_issue_19_a_19_01_single_writer_mapping.py` 指向已删模块；`test_issue_19_a_19_02_migration_reliability.py` 带 `skipif(True)`，该域基本处于"有代码、无有效验证"状态。

---

## 4. 门禁建议：把"跑了什么、跳了什么"变成可审计的产物

### 4.1 分四档，每档一条命令、一个固定产出

| 档 | 安装成本 | 覆盖范围（实测） | 命令 |
|---|---|---|---|
| **A 标准库档** | 0（无需网络） | 318 文件 / 1819 用例；288 绿、34 整文件跳过 | `python3 -m unittest -q tests.<file>` 逐文件（带超时）或 `scripts/test_matrix.py --tier=A` |
| **B 轻量档** | `pip install pytest jsonschema`（纯 Python，无服务） | 368 文件（+50），新增可用：`test_memory_boundaries`(44)、`test_value_management`(8)、`test_blackboard_workflow_replay`(1) | 同上，`--tier=B` |
| **C 全量档** | `pip install -r requirements-platform.txt` | 482 文件（494 − 12 legacy） | `python -m unittest discover -s tests -t . -q` |
| **D 服务档** | + PG16/pgvector、Redis7、Vault | CI `platform-integration.yml` 列的 19 个集成文件 | `python -m unittest tests.test_platform_postgres_integration ... -v` |

落地要点：

- **A 档必须是"逐文件 + 超时"驱动**，不能直接 `discover`。当前 `test_delegation_task_center_executor`、`test_langgraph_run_executor` 会无限期挂住，`discover` 因此不可用。建议在测试驱动脚本里对每个文件设 60s 超时，并把"挂起"单独记一类，而不是算成失败。
- **B 档要成为默认档**：`jsonschema` 是安全网关与工作流编译的硬依赖，把它放进"零服务依赖"档，等于用一行安装把最敏感模块的 40+ 用例从"默认不跑"变成"默认跑"。
- **D 档不要静默跳过**：现在 27 个 `*_postgres_integration` / `*_redis_*` 文件靠 `@unittest.skipUnless(DSN, ...)` 在本地整文件跳过（`test_service_identity_authorization_integration.py`、`test_quota_postgres_integration.py`、`test_tenant_creation_integration.py` 等），报告里必须把"因缺 DSN 跳过"和"通过"分开计数，否则身份授权的集成验证等于不存在。

### 4.2 统一 runner（否则永远有 95 个用例是隐形的）

现状是 unittest 与 pytest 混用：

- 17 个文件是纯 pytest 函数式（`test_batch_workbench_ui.py`、`test_runtime_reliability.py`、`test_scheduler_api.py`、`test_value_management.py` …），CI 的 `unittest discover` 对它们**不报错也不执行**；
- 38 个文件带 `pytestmark = pytest.mark.skipif(True, ...)`，一旦换成 pytest runner 就变成 247 个永久跳过；
- `test_runtime_reliability.py` 里的模块级 `async def test_` 还需要 pytest-asyncio，否则报 "async def functions are not natively supported"（实测 4 个失败、3 个通过）。

建议：**CI 主测试命令改为 `python -m pytest -q tests`（补 `pytest-asyncio`），unittest 保留为兼容层**，并在切换前先删掉全部 `skipif(True)`。这样 95 个隐形用例能被收集进来，1573 个 `IsolatedAsyncioTestCase` 用例也能用同一套口径统计。

### 4.3 每条交付必须贴的四行"验证声明"

```text
tier: A|B|C|D        # 本次实际跑到的最高档
ran:  <用例数>        # 实际执行
failed: <数量>        # 失败明细见下
blocked: <文件数> + <首要原因>   # 例如 "126 files: fastapi/yaml/sse-starlette 未安装"
```

配套两条硬规则：

1. **禁止新增 `pytestmark = pytest.mark.skipif(True)`**。跳过必须写成 `@unittest.skipUnless(<env>, "<原因> + issue 号>")`，且原因要进 4.3 的 `blocked` 行。
2. **`blocked` 清单落盘为 CI artifact**（`test-matrix-A.json` / `-B.json`），评审时只 diff 这份清单，就能看出"这次改动让哪批用例从可跑变不可跑"。

### 4.4 再加一道"导入冒烟"闸门

22 个失效文件的共同点是"顶层 import 一个不存在的模块"。加一个静态检查（新文件或并入 `scripts/release_gate.py`）：解析每个 `tests/test_*.py` 的顶层 import，只要出现 `db`、`agency`、`gui`、`policy`、`browser`、`conversation`、`feishu_bot`、`ratelimit`、`memory`、`vectors` 等不在"允许清单"里的名字就失败。成本几十行，能永久堵住这类回归。

---

## 5. 修复与补齐的优先顺序（按风险）

| 优先级 | 事项 | 依据 | 责任方 |
|---|---|---|---|
| **P0-1** | 处理 22 个失效文件（删 18、改 4），让 `unittest discover` 回到"能给出有效结论"的状态 | 当前 CI 主作业必红；`tests.test_blackboard` 单跑即 `FAILED (errors=1)` | 测试（我）牵头，改动前逐条说明覆盖归属 |
| **P0-2** | 修前端三档：`pnpm test` 8 个失败、`pnpm typecheck` 13 错、`pnpm lint` 14 错；重点查 `src/lib/auth/session.test.ts` 的 `skip_parseSessionInfo` 与 `src/App.tsx` 的 `GlobalSearch`/`Dashboard` 残留 | 门禁全红，且呈现"改到一半的回退"特征 | 前端 |
| **P0-3** | 迁移编号冲突：`agent_platform/storage/postgres` 26 组重复编号 + 135 个缺 `.sha256`；把 `scripts/validate_migrations.py` 接进 CI 与 `release_gate.py` | 实测 `valid=False`、161 个 issue；同号导致执行顺序不确定 | 后端 + 架构师定编号规约 |
| **P1-4** | 补 `agent_platform/feishu/listener.py` 用例（解析/白名单/意图匹配，纯逻辑可零依赖），承接 `test_feishu_commands.py` 的 34 条意图 | 652 行、常驻进程、0 用例，且是 legacy 能力的接替者 | 后端 + 测试 |
| **P1-5** | 补 `agent_platform/scheduling` 用例（`PostgresSchedulerService` 认领/重复执行/FeishuNotifier 失败路径） | 1252 行、已接生产、0 用例 | 后端 + 测试 |
| **P1-6** | 把 `jsonschema` 纳入 B 档；让 `test_tool_gateway.py`（17）、`test_issue_21_c_21_02_*`（27）、`test_tool_registry_catalog.py`、`test_registry_runtime_assembly.py` 默认跑起来 | 工具安全网关的核心正/负向用例现在默认 error | 测试（改文档与矩阵），无需改代码 |
| **P1-7** | 清掉 38 个 `skipif(True)`、把 17 个 pytest 风格文件纳入统一 runner | 247 + 95 个用例当前是"假绿/隐形" | 测试 |
| **P2-8** | 修零依赖下失败的 7 个真问题（见附录 A），每个都要给出"期望 vs 实际" | 这些是与环境无关的确定性失败 | 归属开发修，测试出复现 |
| **P2-9** | 给 2 个挂起用例加超时/打桩，使 A 档可在 60s/文件 内跑完 | `discover` 不可用的直接原因 | 测试 |
| **P2-10** | 补 stdlib 层的跨租户隔离用例（现在主要靠 API 层，本地自证率仅约 60%） | 多租户是产品命门，但断言集中在跑不起来的 API 文件里 | 后端 + 测试 |
| **P3-11** | 删除 `agent_platform/switching`（死代码）、`tools/debt_check.py` 的 `import db`、`pyproject.toml` ruff include 里的死文件条目 | 都是"小刀口，不修一直误导人" | 后端 |

---

## 附录 A：本次发现的可复现缺陷（交对应开发修）

| # | 现象 | 复现 | 期望 vs 实际 | 判定 |
|---|---|---|---|---|
| A1 | 审计写入器**先连库再校验** | `python3 -m unittest -v tests.test_audit_input_validation` | 期望非法 `tenant_id/actor_id/subject_id/action/outcome/detail` 在建立连接前抛 `ValueError`；实际 7 个子用例全部触发连接（`agent_platform/security/audit.py:64-75` 的 `record()` 先 `await self._connect()`，校验在 `record_on_connection()` 里） | 真缺陷（低危，但违反 fail-closed） |
| A2 | 凭证创建回滚后**密钥残留** | `python3 -m unittest tests.test_credential_audit_atomicity` | 期望 `backend.values == {}`；实际残留 `secret://tenant-a/credentials/<id>` | 真缺陷（疑似泄漏，需后端确认事务边界） |
| A3 | 工单 worker 拿不到租约令牌 | `python3 -m unittest tests.test_workbench_task_runtime` | 期望 worker 认领并执行；实际 `ValueError: lease_token must be a positive integer`（4 个用例失败，`0 != 1`） | 真缺陷或测试桩不匹配，需后端判定 |
| A4 | 迁移脚本对非法文件名**退出码不符** | `python3 -m unittest tests.test_postgres_migration_script` | 期望 `returncode == 2`；实际 `1`（`scripts/migrate_postgres.sh`） | 真漂移（脚本或测试） |
| A5 | `release_lease` 参数绑定与断言不一致 | `python3 -m unittest tests.test_issue_889_l3_t39_fencing_token` | 断言 `params[-2:] == (12, 12)`；实际 `('worker-a', 12)`（`agent_platform/runtime/postgres_lifecycle.py:500-507` 只有一处 `lease_token=%s`） | 需确认：是丢了重复校验，还是测试过期 |
| A6 | 嵌入维度校验与用例数据不符 | `python3 -m unittest tests.test_knowledge_embedding` | 代码只接受 `(1024, 1536)`，用例喂了别的维度 | 测试数据漂移（改测试） |
| A7 | 前端会话解析函数被"加前缀禁用" | `cd frontend && pnpm test src/lib/auth/session.test.ts` | 用例 `import { skip_parseSessionInfo }`，`src/lib/auth/session.ts` 无此导出；同时 `src/App.tsx:380` `GlobalSearch` 属性不匹配、`Dashboard` 未使用 | 疑似未完成的回退，交前端确认 |

## 附录 B：本次评审用到的可复现命令

```bash
# 1) 分类：哪些测试文件能导入
python3 - <<'PY'
import subprocess, sys
from pathlib import Path
for p in sorted(Path("tests").glob("test_*.py")):
    r = subprocess.run([sys.executable, "-c", f"import tests.{p.stem}"],
                       capture_output=True, text=True)
    print("OK " if r.returncode == 0 else "ERR", p.stem,
          "" if r.returncode == 0 else r.stderr.strip().splitlines()[-1][:90])
PY

# 2) A 档逐文件执行（务必逐文件 + 超时，直接 discover 会挂住）
for f in tests/test_*.py; do
  mod="tests.$(basename "$f" .py)"
  timeout 60 python3 -m unittest -q "$mod" 2>&1 | tail -3
done

# 3) B 档
python3 -m pip install --target /tmp/vendor pytest jsonschema
PYTHONPATH=/tmp/vendor:. python3 -m pytest -q tests/test_tool_gateway.py

# 4) 迁移校验（真实目录）
python3 -c "
from pathlib import Path
from scripts.validate_migrations import validate_migrations
r = validate_migrations(Path('agent_platform/storage/postgres'))
print(r['valid'], r['migration_count'], r['verified_checksum_count'], len(r['issues']))
"

# 5) 前端三档
cd frontend && pnpm install --frozen-lockfile && pnpm test && pnpm typecheck && pnpm lint
```
