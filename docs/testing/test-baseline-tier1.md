# 测试基线第一刀：失效用例清理 + 无依赖基线

> 责任人：测试；范围：`tests/`（后端）。本轮**不改**业务代码、`agent_platform/storage/postgres/` 迁移文件、`frontend/`、`.github/workflows/`。
> 仓库：Agent-pingtai @ `9964492`（工作区改动未提交、未推远端）。

## 0. 结论先行

| 项 | 结果 |
| --- | --- |
| 纯标准库基线 | `python -m unittest discover -s tests -t . -q` → **Ran 1981 tests / OK (skipped=393, expected failures=1)**，退出码 0，耗时 ~10.7s |
| 单文件矩阵（474 个 `tests/test_*.py`） | 468 通过 / 6 个 `NO TESTS RAN`（纯 pytest 风格，unittest 下 0 用例）/ 0 失败 / 0 挂死 |
| 失效文件 | 22 个：删 20、改 2（保留仍有效的断言） |
| 需可选依赖的模块 | 157 个改为“缺依赖即干净跳过”，不再报 ImportError |
| 零依赖真实失败 | 10 个文件定位完毕：9 个是测试侧问题（已修）、1 个是实现缺陷（已隔离并留证据） |
| 挂死用例 | 2 个全部解除，均非真实死锁（详见 §4） |
| 有依赖档现状（供参考） | 402 通过 / 70 红 / 2 挂起；其中 46 个红灯文件含 `pytestmark = skipif(...)`（详见 §6、§7） |

**一句风险提示**：`pytestmark = pytest.mark.skipif(True, ...)` 只有 pytest 生效，在 unittest runner 下**完全无效**。所以这 49 个文件在 pytest 里是“永久跳过”，在 CI 的 unittest 里实际是在跑并且大量是红的——两套 runner 结论相反，这是比“静默忽略”更危险的假绿。

---

## 1. 改动范围

| 类别 | 文件数 | 说明 |
| --- | --- | --- |
| 删除 | 20 | 被测模块已整体删除（见 §2） |
| 重写保留 | 2 | `test_issue_19_a_19_01_single_writer_mapping.py`、`test_issue_8_c_8_05.py` |
| 加“可选依赖守卫” | 157 | 缺少可选依赖时模块级 `SkipTest`，跳过原因写明缺哪个包 |
| 加“按类/按用例跳过” | 14 | 同一文件里只有部分用例需要可选依赖，避免整模块跳过丢失覆盖 |
| 修测试断言/夹具 | 9 | 见 §3 |
| 业务代码 / 迁移 / 前端 / CI | 0 | 未触碰 |

所有改动均在 `tests/` 内；`git status` 只有 `tests/` 的 M/D。

依赖守卫的写法（示例，`tests/test_platform_api_app.py`）：

```python
try:
    from fastapi.testclient import TestClient
except ModuleNotFoundError as _exc:  # 可选依赖缺失：整模块干净跳过，不计为失败
    import unittest
    raise unittest.SkipTest(f"缺少可选依赖 {_exc.name!r}") from _exc
```

已知限制：模块级 `SkipTest` 在 `unittest discover` 下显示为 `skipped`，但用 `python -m unittest tests.xxx` 直接点名跑单模块时会显示为 ERROR（unittest 的既有行为）。CI 用的是 discover，不受影响；本地跑单模块请用
`python -m unittest discover -s tests -t . -p test_xxx.py`。

---

## 2. 22 个失效文件处置清单

根因：`db.py` / `gui.py` / `policy.py` / `browser.py` / `conversation.py` / `feishu_bot.py` / `feishu_commands.py` / `ratelimit.py` / `memory.py` / `vectors.py` / `probe.py` / `boss.py` / `console.py` / `tools/erd.py` 已随 legacy 代码整体删除；`agency/` 现在只剩数据目录（`apps/ config.json plans/ policies/ state/`），是空命名空间包，`import agency` 成功但任何 `agency.xxx` 都是 AttributeError。

| # | 文件 | 原本在验什么 | 处置 | 覆盖去向 / 理由 |
| --- | --- | --- | --- | --- |
| 1 | `test_blackboard.py` | legacy 黑板结论注入、事件按日去重 | 删 | `agent_platform/blackboard/*` + `test_blackboard_api / _event_delivery / _event_replay / _sse / _workflow_replay` 覆盖新实现 |
| 2 | `test_concurrency.py` | 两个进程同时关同一任务、同时追加记忆（SQLite 单写者模型） | 删 | SQLite 存储已删除；等价约束（租约/栅栏）由 `test_issue_889_l3_t39_fencing_token.py`、`test_run_lifecycle.py` 覆盖 |
| 3 | `test_erd.py` | `tools/erd.py` 从 SQLite 生成 Mermaid ERD | 删 | 工具本身已删除，无替代（ERD 现由 `docs/erd.md` 维护） |
| 4 | `test_feishu_commands.py` | 飞书指令解析、白名单、执行 | 删 | `feishu_commands.py` 已删；`agent_platform/feishu/listener.py` 仍在但**无测试**，属覆盖缺口（见 §8） |
| 5 | `test_memory.py` | legacy `memory.py` 的 wm_session 槽位写入/错误路径 | 删 | `agent_platform/memory/*` + `test_memory_service/_retrieval/_conflicts/_deletion/_maintenance` |
| 6 | `test_sync.py` | legacy 事件总线：订阅、时段过滤、去重、死信 | 删 | `agent_platform/events/*` + `test_event_consumer.py`、`test_outbox.py`、`test_webhook_worker.py` |
| 7 | `test_vectors.py` | legacy 向量检索降级与错误路径 | 删 | `agent_platform/knowledge/*`；`test_issue_10_a_10_04_legacy_vectors_strategy.py` 已明确记录 “vectors.py legacy removed” |
| 8 | `test_contract.py` | 真实模型 / 真实飞书调用契约（默认跳过） | 删 | `agency.LLMClient` 已不存在，文件只会永远输出 skipped；真实供应商契约属仓库边界外 |
| 9 | `test_import.py` | `agency` 工作区导入原子性、覆盖保护、备份 | 删 | `agency.py` CLI 已删除，无对应实现 |
| 10 | `test_state.py` | `agency.task_state` 纯函数状态判定 | 删 | 实现已随 agency 删除；注意 `tools/debt_check.py#L127` 仍在检查 `task_state` 源码，该检查也已失效（见 §8） |
| 11 | `test_ratelimit.py` | legacy `ratelimit` 的 token 估算与本地限流 | 删 | `agent_platform/quotas/token_estimator.py` + `test_quota_token_estimator.py`、`agent_platform/quotas/*` |
| 12 | `test_message_gate.py` | `boss`/`console`/`conversation` 的消息闸门与数据边界 | 删 | 三个模块全部删除；会话侧由 `test_session_assets.py`、`test_session_data_model.py` 覆盖 |
| 13 | `test_browser.py` | `browser.py` 选择器、计划校验、命令脱敏 | 删 | 浏览器自动化不在平台边界内，实现已删 |
| 14 | `test_conversation.py` | legacy 多轮会话上下文（按人隔离、闲置重置） | 删 | `agent_platform/control_plane/sessions_assets.py` + `test_session_assets.py` / `test_session_data_model.py` |
| 15 | `test_feishu_config.py` | 飞书域名/时区配置默认值 | 删 | `feishu_bot.py` 已删 |
| 16 | `test_policy.py` | legacy `policy.py` 策略校验、模型选择、降级链 | 删 | `agent_platform/resilience/offline_policy.py` + `test_offline_policy.py`、`test_policy_snapshot_file_store.py` |
| 17 | `test_gui.py` | macOS GUI 操作层：注册表、会话、预检、只读感知 | 删 | `gui.py` 已删，属桌面自动化，超出平台边界 |
| 18 | `test_gui_actions.py` | GUI 动作执行、校验与停手 | 删 | 同上 |
| 19 | `test_gui_night.py` | GUI 夜间策略、预授权、回执 | 删 | 同上 |
| 20 | `test_probe.py` | `probe.py` 默认关闭、产物隔离、结论固化 | 删 | `probe.py`、`gui.py` 均已删 |
| 21 | `test_issue_19_a_19_01_single_writer_mapping.py` | 切换各阶段只能有一个权威写者；**另**含 `legacy_inventory`（迁移资产清单/业务映射校验） | **改** | `plan_write`/`CutoverPhase` 仍在使用且有价值：保留 2 个“单写者”用例，删掉依赖已删除模块的 3 个用例 |
| 22 | `test_issue_8_c_8_05.py` | 会话/资产/连接器按 project 隔离；**另**含 `legacy_conversation_adapter` | **改** | 隔离用例测的是在役模块（`control_plane.data_connectors`、`sessions_assets`），保留 2 个；删掉 legacy 适配器的 2 个类 |

处置后：22 → 20 删除、2 重写（保留 4 个仍在验在役代码的用例，`python -m unittest` 实测 4/4 通过）。

---

## 3. 零依赖也失败的真实问题：判断与证据

判定口径：能证明“实现按契约行为正确、测试断言与技术现实不符”的，改测试；能证明“实现对契约违约”的，留证据并隔离，交对应开发。

| # | 文件 / 用例 | 现象 | 判断 | 处理与证据 |
| --- | --- | --- | --- | --- |
| 1 | `test_audit_input_validation.py::test_writer_rejects_invalid_identity_action_and_detail_types` | 7 个 subTest 全失败，`AssertionError: invalid input must not connect` | **实现缺陷** | `agent_platform/security/audit.py#L69` 的 `record()` 先 `await self._connect()`，再在 `record_on_connection()` 里校验；而同文件 `list_events()`（`#L88-99`）与 `record_on_connection()` 都是先校验后碰库。复现：`PostgresAuditWriter(lambda: self.fail(...))` 传非法 `action=None` → 连接被打开。**已用 `@unittest.expectedFailure` 隔离**（修好后会变成 unexpected success 提醒摘标记），实现侧请后端修 |
| 2 | `test_issue_15_l2_t29_tool_effect_production_wiring.py::test_audit_adapter_writes_started_and_completed_to_postgres_writer` | `AssertionError: 0 != 2` | 测试错 | `audit_writer` 是 `AsyncMock(spec=PostgresAuditWriter)`，适配器调用的是 `writer.record(...)`，不是把 writer 当函数调；断言应看 `audit_writer.record.await_count` |
| 3 | `test_issue_889_l3_t39_fencing_token.py::test_release_checks_supplied_token_in_update_predicate` | `('worker-a', 12) != (12, 12)` | 测试错（过度绑定实现细节） | 实现 `release_lease`（`agent_platform/runtime/postgres_lifecycle.py#L500`）的栅栏条件在 `WHERE ... AND lease_token=%s`，token 只传一次；改为断言 `AND lease_token=%s` 在 SQL 中且末位参数为 12 |
| 4 | `test_postgres_migration_script.py::test_rejects_unexpected_migration_filename` | 退出码 `1 != 2` | 测试错（隐性依赖宿主机 `psql`） | `scripts/migrate_postgres.sh#L8` 先 `command -v psql`，本机/CI 无 psql 时在文件名校验前就以 1 退出。测试补一个桩 `psql`（与同文件第 1 个用例一致），让校验走到文件名分支 |
| 5 | `test_credential_audit_atomicity.py::test_create_rolls_back_metadata_and_revokes_unindexed_secret` | `backend.values` 里残留明文 `new-secret` | 测试错（假件伪造了“后端已销毁”事实） | 测试假 `_SecretMetadata.revoke_all/revoke_version` 把 `revoked_at` 当 `backend_revoked_at` 写入，导致 `list_pending_revocations()` 立刻为空、真正的 vault 撤销被跳过；真实 `PostgresSecretMetadataRepository.revoke_all`（`agent_platform/security/secrets.py#L204`）只翻 status、保留 `backend_revoked_at IS NULL`。改假件 |
| 6 | `test_workbench_task_runtime.py`（4 个用例） | `ValueError: lease_token must be a positive integer`，`succeeded 0 != 1` | 测试错（假 store 未实现 fencing 契约） | `RunExecutionWorker` 要求认领快照带正数 `lease_token`（Postgres 侧由 `lease_token=r.lease_token+1` 产生，见 `postgres_lifecycle.py#L371`）；测试假 store 的 `claim_workbench_tasks` 直接返回 `lease_token=0` 的快照。改假 store：认领时递增 token，`release_lease` 接受 `lease_token` 关键字 |
| 7 | `test_issue_614_runtime_composition.py::test_missing_task_record_releases_claimed_lease_without_resolving_executor` | 期望 `skipped=1`，实际 `failed=1` | 测试错（同上，假 store 签名漂移） | 假 store 的 `release_lease(tenant_id, run_id, worker_id)` 缺 `lease_token=` 关键字 → TypeError 被 worker 的兜底 `except` 吞成 failed；快照也缺 `lease_token`。补齐后按契约返回 skipped |
| 8 | `test_knowledge_embedding.py`（3 个用例） | `ValueError: embedding dimensions must be one of (1024, 1536)` | 测试错（早于维度约束） | `agent_platform/knowledge/embedding.py#L28` 强制 1024/1536，`test_embedding_dimension_baseline.py` 已把该约束写成契约；测试改用 1024 维向量 |
| 9 | `test_delegation_task_center_executor.py`（8 个用例 + 1 个挂死） | `PermissionError: child Run root identity must be inherited from its parent` 等 | 测试错（夹具落后于新增的委派安全校验） | 实现新增 `root_run_id` / `ancestor_agent_ids` / `delegation_depth+1` 校验（`delegation_task_center.py#L144-156`）；夹具补齐这三项；`test_child_cannot_reset_persisted_budget_root` 的报错文案跟随实现改为 “root identity must be inherited”；媒体用例补 `allowed_tools`（实现要求工具集与已发布 Agent 完全一致） |
| 10 | `test_issue_27_a_27_01_credential_acceptance.py`（4 个用例） | `RuntimeError: credential creation requires transactional audit support` | 测试错（假 repository 缺少协议方法） | `CredentialRepository` 协议已改为 `create_with_audit / grant_with_audit / revoke_with_audit`（`agent_platform/security/credentials.py#L44-55`）；假件补三个方法 + `RecordingAudit.record_on_connection` |

另外 14 个文件的失败**不是**真实缺陷，而是“用例运行期才 import 可选包”（`jsonschema` / `psycopg` / `prometheus_client` / `sse_starlette` / `mcp` / `fastapi` / `redis`）。已改成按类/按用例 `@unittest.skipUnless(...)`，只跳过真正需要依赖的部分，不再整模块丢失覆盖。

---

## 4. 两个挂死用例的结论

| 文件 | 现象 | 根因 | 结论 |
| --- | --- | --- | --- |
| `test_delegation_task_center_executor.py::test_parent_cancellation_during_submit_cancels_persisted_child` | 永久 `await`，整批 discover 卡死 | **不是死锁**：`execute_child` 在提交前因夹具缺 `root_run_id` 抛 `PermissionError`，用例却 `await submit_started.wait()` 等一个永远不会触发的 Event | 修夹具后不再挂起，15 个用例全绿 |
| `test_langgraph_run_executor.py::test_cancellation_stops_graph_task_and_marks_run_interrupted` | 永久 `await` | **不是死锁**：执行链 `execution._invoke_graph` 会 import `agent_platform.streaming.context`，缺 `sse_starlette` 时抛 `ModuleNotFoundError`，图根本没启动，用例同样在等“图已开始”的 Event | 给该模块加 `sse_starlette` 守卫：无依赖档干净跳过 1 个模块，有依赖档 17 个用例正常跑 |

两个挂死都是“前置失败 + 用例用无限等待同步”造成的，属于测试自身缺少超时保护。建议后续给这类 Event/轮询同步的用例统一加 `asyncio.wait_for(..., timeout)`（本轮未做，避免扩大改动面）。

---

## 5. 命令实际输出

纯标准库档（本轮验收口径）：

```
$ python -m unittest discover -s tests -t . -q
Ran 1981 tests in 10.706s

OK (skipped=393, expected failures=1)
$ echo $?
0
```

（输出里还会出现若干被测代码自己打印的日志，例如 `ACCEPTANCE REPORT: NO-GO`、`circuit ... closed→open`，那是 `test_*` 里被测服务/脚本的正常 stdout，不影响退出码。）

单文件矩阵（每个文件独立进程 + 超时，防止挂死拖垮整批）：

```
files: 474 {'pass': 468, 'fail': 6}
```

6 个 `fail` 全部是 `rc=5 NO TESTS RAN`——纯 pytest 风格模块，在 unittest 下没有任何 `TestCase`，既不算过也不算错，但**覆盖为 0**（清单见 §6 C 档）。

有依赖档（venv + fastapi/psycopg/redis/sse-starlette/jsonschema/prometheus-client/mcp/langgraph 等，无 PG/Redis 服务）：

```
files: 474 {'pass': 402, 'TIMEOUT': 2, 'fail': 70}
aggregate: Ran 2571 tests / failures=44 / errors=42 / files_fail=70
```

其中 46 个红灯文件含 `pytestmark = pytest.mark.skipif(...)`；2 个挂起是 `test_backup_recovery_scripts.py`、`test_blackboard_sse.py`（需外部服务/脚本）。这一档是“现状快照”，不是本轮验收目标。

lint（仓库 `ruff` 配置，改动文件对比 `HEAD`）：

```
NEW lint violations vs HEAD: 0
total current violations on changed files: 325 | HEAD: 330
```

---

## 6. 基线清单

### A 档：不装任何可选依赖就能跑（CI 最小门禁）

- 命令：`python -m unittest discover -s tests -t . -q`
- 结果：1981 个用例，全绿（393 skipped 是 §B/C 档的说明性跳过 + 用例内显式 skip）
- 条件：Python ≥3.11，其余为零；无需 PG / Redis / MinIO / 网络

### B 档：需要可选依赖才能跑（缺则干净跳过，装上即恢复）

157 个模块按“第一个缺失的包”归组（`SKIP: 缺少可选依赖 'x'`）：

| 缺什么 | 模块数 | 装什么（`requirements-platform.txt` 已含） |
| --- | --- | --- |
| `fastapi` | 81 | fastapi / uvicorn |
| `pytest` | 59 | pytest（这些文件用 pytest 风格写，无 pytest 时整模块跳过） |
| `yaml` | 6 | PyYAML |
| `sse_starlette` | 5 | sse-starlette |
| `httpx` | 2 | httpx |
| `psycopg` | 2 | psycopg[binary,pool] |
| `starlette` | 1 | fastapi 传递依赖 |
| `cryptography` | 1 | cryptography |

另有 14 个文件是“模块可导入、但个别用例需要依赖”，用 `@unittest.skipUnless` 精确跳过（单文件实测合计 69 个 skipped，含这些文件原有跳过），装上依赖即自动恢复，不影响同文件其余用例。

### C 档：目前不产生覆盖（必须处理）

1. **17 个纯 pytest 模块**在 unittest 下 0 用例（`def test_*` 函数，无 `TestCase`）。其中 6 个在“单模块 discover”下直接 `rc=5 NO TESTS RAN`，另外 11 个返回 0 但同样一个用例都没跑：
   `test_batch_workbench_ui`、`test_continuous_runtime_drill`、`test_disaster_recovery_evidence`、`test_graph_workbench_ui`、`test_issue_848_l4_t09_evidence_matrix`、`test_production_quota_wiring`、`test_bootstrap_prompt_capabilities`、`test_disaster_recovery`、`test_issue_14_c_14_05_responsive_workbench`、`test_issue_755_e_office_bootstrap`、`test_platform_ops`、`test_platform_web`、`test_platform_workbench_flow_ui`、`test_replay_workbench_ui`、`test_runtime_reliability`、`test_scheduler_api`、`test_value_management`
2. **49 个文件**带 `pytestmark = pytest.mark.skipif(True, ...)`（38 个是单行 `skipif(True`，其余为多行写法）。注意：它在 unittest 下**不生效**，所以这些用例在 CI 主 job 里实际是在跑，且 §5 的有依赖档显示其中 46 个文件是红的。把 `reason` 看一遍可以发现绝大多数不是“环境不适配”，而是**断言漂移/实现改写**（如 `matching service stub`、`version count 1 vs 2`、`STEP_START vs STEP_PERSISTED order`、`ValueError not raised`）。

### D 档：显式隔离的已知缺陷（1 个）

- `test_audit_input_validation.py::test_writer_rejects_invalid_identity_action_and_detail_types` → `@unittest.expectedFailure`，理由与复现路径见 §3-1。实现修好后该用例会报 “unexpected success”，提醒摘掉标记。

---

## 7. CI 该改成什么（本轮不动 workflow，只给建议）

1. **新增“零依赖基线” job（最高优先级）**：不装任何依赖，直接
   `python -m unittest discover -s tests -t . -q`。
   作用是把“不装可选依赖也能绿”钉成硬门禁，防止后来者再把 import 失败混进主 job。
2. **主 job 明确分档**：现有 `test` job 装了 `-r requirements-platform.txt ... pytest`，建议在 job 名/步骤名上标注“有依赖档”，并单独输出
   `python -m unittest discover -s tests -t . -q` 的完整统计，便于对比 §5 两档数字。
3. **禁止新增无条件跳过**：加一个 grep 门禁，命中 `pytestmark = pytest.mark.skipif(True`、`@unittest.skip(`（无 reason）即失败。理由见 §6-C2：它在 unittest 下是空操作，等于把红灯藏在“看起来跳过了”的注释里。
4. **纯 pytest 模块二选一**：要么迁成 `unittest.TestCase`（当前 runner 才能执行），要么在 CI 里单开一个 `pytest -q tests/` 步骤并明确纳入验收。现状（unittest 跑、pytest 不跑）等于两套 runner 都不完整。
5. **单模块调试统一用 discover**：`python -m unittest discover -s tests -t . -p test_xxx.py`。直接 `python -m unittest tests.test_xxx` 会把“模块级跳过”显示成 ERROR，容易被误读成新故障。
6. **lint 覆盖**：`[tool.ruff] include` 是白名单，导致 `tests/` 大部分文件不被 lint；而 CI 用显式路径传文件时又会绕过白名单，两种行为不一致。建议改成 `extend-exclude`（黑名单）+ 分批把 `tests/` 纳入，本轮改动已保证 **0 新增 lint 违规**（见 §5）。
7. **依赖安装注意**：`requirements-platform.txt` 目前钉 `cryptography>=50,<51`，本环境镜像最高 49.0.0，`pip install -r requirements-platform.txt` 直接解析失败；CI 一旦镜像刷新滞后会整步失败。建议放宽或改成 `>=49`。
8. 若要把“有依赖档”也变成门禁：先修 §6-C2 的 49 个文件，再打开；否则它一直是红的，红灯会失去信号意义。

---

## 8. 遗留与下一步

1. **`agent_platform/security/audit.py` 校验顺序**（§3-1）等后端修；修完摘掉 `expectedFailure`。
2. **`agent_platform/feishu/listener.py` 无测试**：legacy 飞书用例删掉后这块没有覆盖，建议补（至少白名单与消息落库边界）。
3. **`tools/debt_check.py`** 仍在检查已删除的 `memory.py` / `task_state` 源码，检查项已失效，建议一并清理（不在本轮范围，未改）。
4. **49 个 `skipif(True)` 文件**：建议按 `reason` 分两类处理——「实现已改写」（改断言/删用例）与「环境不适配」（改成显式 `skipUnless(条件)` 并写清需要什么），不要继续用恒真跳过。
5. **17 个纯 pytest 模块**：优先迁 `unittest`（或改 CI 用 pytest），否则这 95 个用例永远不执行。
6. **挂死防护**：给“Event + 无限等待”的异步用例统一加超时，避免前置失败再次变成整批卡死。
7. **有依赖档 70 红**：其中大部分应随第 4 条收敛；剩余部分需要 PG/Redis 服务，建议放到独立的 integration job。
