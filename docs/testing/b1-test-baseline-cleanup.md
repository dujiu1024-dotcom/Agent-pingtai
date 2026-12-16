# B1 测试基线与假绿清理交付清单

- 批次：B1-01 统一测试入口 / B1-02 假绿清理
- 负责人：测试工程师
- 日期：2026-12-15
- 结论：入口已统一为 `python -m pytest -q`；494 个测试文件逐条归类，清理后 471 个文件全部被 pytest 收集（0 个未收集）。**验收「pytest -q 退出码 0」尚未达成**：仍有 1 个用例（7 条子断言）暴露产品侧校验顺序缺陷，已在文末交后端开发，未用 skip/xfail 掩盖。
- 分支：`trae/b1-test-baseline`（本地 commit，未推 main）

## 一、执行命令与结果

```bash
# 全量（Python 3.12.14 + requirements-platform/knowledge-parsers/harness-strands + pytest/pytest-asyncio）
python -m pytest -q
# → 2274 passed, 437 skipped, 1 failed（tests/test_audit_input_validation.py，7 条子断言）
#   收集 2711 条，471 个测试文件；退出码 1

python scripts/check_test_inventory.py
# → collected=2711 files=471 baseline=2700，退出码 0

python -m pytest -q tests/test_delegation_task_center_executor.py
# → 15 passed（原 8 failed + 1 hang 被 --ignore 掩盖，已修复测试夹具）
```

未验证部分（环境缺依赖/服务）：

- PostgreSQL 16、Redis 7、MinIO、Vault 集成用例：全部按既有逻辑 skip，未做真实服务联调。
- 本机无 `psql`：`test_postgres_migration_script.py` 1 条用例按 `skipUnless(shutil.which("psql"))` 跳过，CI 装有 psql 时执行。
- 前端 lint/typecheck/vitest/Playwright：本批次未执行，3 个待移植 UI 断言以接手方案交付。
- GitHub Actions 实际运行：未触发远端 CI，仅本地校验 YAML 可解析。

## 二、B1-01 统一入口改动

| 项目 | 改动 |
|---|---|
| `pyproject.toml` | 删除 `addopts` 中 19 条 `--ignore`，保留 `testpaths=["tests"]` 与 `norecursedirs=["agency"]` |
| `.github/workflows/ci.yml` | 主测试 job 改为 `python -m pytest -q`；新增 `scripts/check_test_inventory.py` 收集数门禁；lint 改为只检查未删除的改动文件（`--diff-filter=ACMR`） |
| 其余 6 个 workflow | 全部 `python -m unittest ...` 改为 `python -m pytest ...`，模块名 `tests.foo` 改为 `tests/test_foo.py`；安装步骤统一补 `-r requirements-test.txt` |
| `README.md` | 「单元测试」改为 `python -m pytest -q`，并写明有/无平台依赖两种安装方式 |
| `requirements-test.txt`（新增） | `pytest`、`pytest-asyncio`，与平台依赖分开，避免污染运行时依赖 |

### 19 条 pytest --ignore 逐条处置

| 文件 | 原守护验收点 | 处置 | 接手方 | 接手方式 | 验证用例 |
|---|---|---|---|---|---|
| test_blackboard.py | 黑板结论注入、唤醒原因、按日去重 | 删除 | 无（legacy db/agency 已移除） | 由现代黑板测试覆盖 | `pytest -q tests/test_blackboard_api.py tests/test_blackboard_event_delivery.py tests/test_blackboard_event_replay.py` |
| test_browser.py | 浏览器选择器、命令脱敏、会话执行 | 删除 | 无（computer-use 不属平台边界） | 无替代，接入外部工具后另立 | — |
| test_concurrency.py | 两进程并发关任务、追加记忆 | 删除 | 无（SQLite CLI 已移除） | 无替代 | — |
| test_console.py | 文件已不存在 | 移除 ignore 条目 | — | 无文件可删 | 收集清单不再出现 |
| test_conversation.py | 多轮会话上下文与按人隔离 | 删除 | 无 | 现代会话用例覆盖 | `pytest -q tests/test_session_conversation_migration.py tests/test_sessions_listing_api.py` |
| test_delegation_task_center_executor.py | 子 Run 租户/项目/模板继承、幂等、工具白名单、媒体产物 | **修复保留** | 测试工程师（已完成） | 补齐 `root_run_id`/`ancestor_agent_ids`/`allowed_tools`，校正错误文案断言 | `pytest -q tests/test_delegation_task_center_executor.py`（15 passed） |
| test_erd.py | SQLite → Mermaid ERD | 删除 | 无 | 无替代 | — |
| test_feishu_commands.py | 飞书指令路由/白名单 | 删除 | 无（飞书接入不在本仓库） | 无替代 | — |
| test_feishu_config.py | 飞书域名/时区默认值 | 删除 | 无 | 无替代 | — |
| test_gui.py | GUI 注册表、会话、预检 | 删除 | 无（操作电脑层已移除） | 无替代 | — |
| test_gui_actions.py | GUI 动作执行/停手 | 删除 | 无 | 无替代 | — |
| test_gui_night.py | 夜间策略/预授权/回执 | 删除 | 无 | 无替代 | — |
| test_memory.py | wm_session 槽位写入 | 删除 | 无 | 现代记忆用例覆盖 | `pytest -q tests/test_memory_service.py tests/test_memory_boundaries.py` |
| test_message_gate.py | 消息闸门、客户视图隔离 | 删除 | 无 | 文件本身为 `skipif(True)` 假绿 | — |
| test_policy.py | 模型策略/降级链 | 删除 | 无 | 现代路由与可靠性用例覆盖 | `pytest -q tests/test_model_runtime_router.py tests/test_runtime_reliability.py` |
| test_probe.py | 探针默认关闭/产物隔离 | 删除 | 无 | 无替代 | — |
| test_ratelimit.py | 本地预算/速率/并发闸门 | 删除 | 无 | 配额用例覆盖 | `pytest -q tests/test_quotas.py tests/test_quota_admission_bounds.py` |
| test_sync.py | 事件订阅/时段过滤/死信 | 删除 | 无 | 现代事件用例覆盖 | `pytest -q tests/test_event_consumer.py tests/test_outbox.py` |
| test_vectors.py | 向量检索降级/错误路径 | 删除 | 无 | 现代向量策略用例覆盖 | `pytest -q tests/test_issue_10_a_10_04_legacy_vectors_strategy.py` |

## 三、B1-02 假绿清单（17 个裸 def test_*；其中 15 个从未被 workflow 执行）

| 文件 | 原守护验收点 | 处置 | 接手方 | 接手方式 | 验证用例 |
|---|---|---|---|---|---|
| test_batch_workbench_ui.py | 静态构建产物与工作台根节点存在 | 保留 | 测试工程师 | 随主套件自动执行 | `pytest -q tests/test_batch_workbench_ui.py` |
| test_bootstrap_prompt_capabilities.py | Prompt 能力需认证+注册表+门禁同时就绪 | 保留 | 测试工程师 | 随主套件自动执行 | `pytest -q tests/test_bootstrap_prompt_capabilities.py` |
| test_continuous_runtime_drill.py | 连续运行演练证据（12 项检查） | 保留 | 测试工程师 | 随主套件自动执行 | `pytest -q tests/test_continuous_runtime_drill.py` |
| test_disaster_recovery.py | 灾备 Runbook 目标/边界、恢复顺序 | 保留 | 测试工程师 | 移除 `skipif(True)`，按现行 Runbook 文案校正断言 | `pytest -q tests/test_disaster_recovery.py` |
| test_disaster_recovery_evidence.py | 灾备演练证据 JSON 校验 | 保留 | 测试工程师 | 随主套件自动执行 | `pytest -q tests/test_disaster_recovery_evidence.py` |
| test_graph_workbench_ui.py | 图工作台 UI 契约（release gate 引用） | 保留 | 测试工程师 | release gate 已改 pytest 执行 | `pytest -q tests/test_graph_workbench_ui.py` |
| test_issue_14_c_14_05_responsive_workbench.py | 响应式/可访问性布局 token | **移植** | 前端开发 | 在 Playwright/vitest 断言渲染后的 computed style 与 `aria-current`，不再断言压缩 bundle token；本文件删除 | 新增 `frontend/e2e/workbench-responsive.spec.ts`，`pnpm test:e2e` |
| test_issue_755_e_office_bootstrap.py | 无认证 Office/Bootstrap 路由 | 保留 | 测试工程师 | 随主套件自动执行 | `pytest -q tests/test_issue_755_e_office_bootstrap.py` |
| test_issue_848_l4_t09_evidence_matrix.py | L4-T09 证据矩阵 186 个原子项完整性 | 保留 | 测试工程师 | 随主套件自动执行 | `pytest -q tests/test_issue_848_l4_t09_evidence_matrix.py` |
| test_platform_ops.py | 运维脚本语法、变更确认、备份入口 | 保留 | 测试工程师 | 移除 `skipif(True)`，确认断言改为校验恢复脚本 `CONFIRM_*`/`RESTORE_*` 令牌 | `pytest -q tests/test_platform_ops.py` |
| test_platform_web.py | Web 工作台默认页/SPA 回退/503 | 保留 | 测试工程师 | 删除已移除的 legacy console 断言，改写为当前 workbench 契约 | `pytest -q tests/test_platform_web.py` |
| test_platform_workbench_flow_ui.py | 工作台 sessions/tasks/approvals/artifacts 流程 | **移植** | 前端开发 | 在 Playwright 断言真实 DOM（`data-view`、重试/取消按钮），不再断言压缩后属性名；本文件删除 | 新增 `frontend/e2e/workbench-flow.spec.ts`，`pnpm test:e2e` |
| test_production_quota_wiring.py | 生产组合使用共享配额存储/服务/维护 Worker | 保留（配额类，不删） | 测试工程师 | 随主套件自动执行 | `pytest -q tests/test_production_quota_wiring.py` |
| test_replay_workbench_ui.py | Replay 导航与持久化视图 API 契约 | **移植** | 前端开发 | 在 Playwright 断言页面导航与请求契约，不再断言压缩 bundle token；本文件删除 | 新增 `frontend/e2e/workbench-replay.spec.ts`，`pnpm test:e2e` |
| test_runtime_reliability.py | 重试/熔断/降级通道 | 保留 | 测试工程师 | 随主套件执行，`pytest-asyncio` 由 `requirements-test.txt` 提供 | `pytest -q tests/test_runtime_reliability.py` |
| test_scheduler_api.py | 调度只读 API 的租户隔离与失败透传 | 保留 | 测试工程师 | 修正 `request.state` principal 注入方式 | `pytest -q tests/test_scheduler_api.py` |
| test_value_management.py | 人效基线/AI 贡献价值计算 | 保留 | 测试工程师 | 随主套件自动执行 | `pytest -q tests/test_value_management.py` |

### 附带清理（同类假绿/收集失败）

- `test_import.py`、`test_state.py`、`test_contract.py`：均为 `skipif(True)` 或依赖 legacy `agency`，删除。
- `test_issue_19_a_19_01_single_writer_mapping.py`、`test_issue_8_a_8_01_contracts.py`、`test_issue_8_c_8_05.py`：导入已删除的 `legacy_inventory` / `legacy_conversation_adapter` 导致收集期报错；删除失效用例，保留仍有效的单写者、会话/资产隔离、连接器契约用例。
- 既有失败用例（SSE 流式断言死锁、Starlette State 注入、FastAPI 懒挂载路由枚举、`lease_token` 夹具签名、嵌入维度策略、审计 outcome 命名、legacy console 断言等）已在测试侧修复，未改产品功能代码。

## 四、未达成项与缺陷交接

**B1-01 验收「pytest -q 退出码 0」未达成，阻塞项 1 个（需后端开发修产品代码）：**

- 用例：`tests/test_audit_input_validation.py::AuditInputValidationTests::test_writer_rejects_invalid_identity_action_and_detail_types`
- 复现：`python -m pytest -q tests/test_audit_input_validation.py` → 7 条子断言失败
- 期望：非法 `tenant_id/actor_id/subject_id/action/outcome/detail` 在建立数据库连接前抛 `ValueError`
- 实际：`agent_platform/security/audit.py` 的 `PostgresAuditWriter.record()` 先 `await self._connect()`，再在 `record_on_connection()` 内校验，触发测试桩 `AssertionError: invalid input must not connect`
- 期望修复：`record()` 先校验参数，或把校验抽成 `record()`/`record_on_connection()` 共用的前置函数
- 接手方：后端开发
- 修复后验证：`python -m pytest -q tests/test_audit_input_validation.py`

除该用例外的全量结果：2274 passed、437 skipped、0 error。
