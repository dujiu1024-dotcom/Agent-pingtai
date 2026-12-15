# B1 六分支集成报告

- 日期：2026-12-15（Asia/Shanghai）
- 仓库：`Agent-pingtai`
- 基线：`main = 4ef79d3`（集成期间未改动、未推送）
- 集成分支：`release/b1-integration`
- 结论：六条 B1 分支已合并，全部门禁通过；唯一偏差是迁移数量为 137（预期写的是 136），已核实为正常增量，详见「四、与预期的差异」。

## 一、输入与合并顺序

按 testing → backend → B1-05 → ops → frontend → architect 顺序合并，每步单独提交。

| 顺序 | 来源 bundle | 原始 ref / commit | 本地落点 | 合并提交 |
|---|---|---|---|---|
| 1 | `trae-b1-test-baseline.bundle` | `refs/heads/trae/b1-test-baseline` `42647f7` | 同名分支 | `bc0d6d1c` |
| 2 | `chore-b1-07-ruff.bundle` | `refs/heads/chore/b1-07-ruff` `95dc321` | 重锚为 `bab368d`（见二.1） | `737e3195` |
| 3 | `b1-05-redline-guard.bundle` | `refs/heads/b1-05-redline-guard` `a8063d1` | 同名分支 | `ccfbe1a4` |
| 4 | `ops-b1-06-b1-08-c3.bundle` | `refs/heads/ops/b1-06-b1-08-c3` `3c5571e` | 同名分支 | `4977d7e1` |
| 5 | `feat-b1-frontend-approval-gates.bundle` | `refs/heads/feat/b1-frontend-approval-gates` `59aa0f8` | 同名分支 | `64cff6de` |
| 6 | `docs-b1-architect-signoff.bundle` | `refs/heads/docs/b1-architect-signoff` `db88949` | 仅取 docs 内容（见二.2） | `3b7a71d0` |

合并后按门禁修复产生两个补充提交：

| 提交 | 内容 |
|---|---|
| `74ba0c77` | `fix(secret-scan)`：默认加载受审 allowlist、登记后端新增 DSN 夹具、删除未使用变量 |
| `f68396ab` | `chore(frontend)`：同步 `pnpm build` 产物到 `agent_platform/web/static/` |

## 二、bundle 恢复处置（两处非正常合并）

### 1. 后端 bundle 缺父提交：`95dc321` 无法直接合并

`git bundle verify` 通过，但 `95dc321` 的父提交 `2bc178a`（已丢失的三段分支链）不在 bundle 内，fetch/merge 均报
`Could not read 2bc178ab... Failed to traverse parents of commit 95dc321`。

处置：用原提交的 tree 与作者信息在 `4ef79d3` 上重建锚点提交 `bab368d`，**tree 与 `95dc321` 完全一致**（`git diff 95dc321 bab368d` 为空），提交信息追加 `re-anchor:` 说明。没有重建 `91b391e / 31527ac / 2bc178a` 三段原分支，原 commit 哈希无法恢复，仅内容可还原。

### 2. 架构 bundle 是重建根提交：只取 docs

`db88949` 是把 `888e9d4` 的 tree 重建为根提交（原父提交 `b1af410` 被浅克隆截断）。直接 merge 会把整棵树当成新增、产生全仓库冲突并带入旧历史。

处置：`git checkout db88949 -- docs/`，只落 7 个 docs 文件（B1-04/B1-05/B2-05/D-04-05-07 契约、`B1-ARCHITECT-SIGNOFF.md`、`B2-01-landing-page-contract.md`、`C2-ruff-gate-conclusion.md`），不把重建根提交并入历史。

## 三、冲突文件与解决方式

### 合并 2（backend）冲突

| 文件 | 类型 | 解决 |
|---|---|---|
| `README.md` | 内容 | testing 的 pytest 段落 + backend 的「代码检查」ruff 段落全部保留 |
| `tests/test_disaster_recovery.py` | 内容 | 取 testing：删除 `skipif(True)`，让用例真实执行；backend 侧改动仅是 ruff 格式 |
| `tests/test_platform_ops.py` | 内容 | 同上，保留 testing 去掉假绿 skip 的版本 |
| `tests/test_issue_614_runtime_composition.py` | 内容 | 取 testing：已用 `_stub_platform_app()` 替代局部 `FastAPI` 导入，backend 的局部导入无意义 |
| `tests/test_workbench_task_runtime.py` | 内容 | 取 testing：新增的 `from dataclasses import replace` 被用例使用，backend 删除它会 F821/F401 |
| `test_browser / test_erd / test_gui / test_gui_actions / test_gui_night / test_import / test_issue_14_c_14_05_responsive_workbench / test_message_gate / test_platform_workbench_flow_ui / test_probe / test_replay_workbench_ui / test_state`（12 个） | 修改/删除 | 保留 testing 的删除意图（legacy/假绿清理），backend 侧只是 ruff 格式，`git rm` |

### 合并 4（ops）冲突

| 文件 | 类型 | 解决 |
|---|---|---|
| `README.md` | 内容 | 以运维重写版为底；把 `unittest discover` 换成 testing 的 `python -m pytest -q` 并补依赖安装说明，另加 backend 的 `git ls-files '*.py' \| xargs ruff check` 检查段 |

### 其余合并

- 合并 1（testing）、3（B1-05）、5（frontend）：无冲突。
- 合并 6（architect）：按二.2 只取 docs，无冲突。
- `pyproject.toml`：testing 删除 19 条 `--ignore addopts` 与 backend 的 ruff `extend-exclude` 同时保留，自动合并成功。
- `.github/workflows/ci.yml`：与 testing 版本完全一致（`git diff` 为空）。
- ops 新增的 `migration-fingerprint.yml`、`secret-scan.yml`：与 ops 分支逐字节一致，未改动。

### 合并后额外修复（门禁红转绿，未用 ignore/xfail）

| 文件 | 问题 | 修复 |
|---|---|---|
| `scripts/secret_scan_allowlist.txt` | 后端 B1-09 新增 `tests/test_configuration_environment.py` 的 URL 转义 DSN 夹具被 `url_basic_auth` 规则命中，导致 `test_repository_scan_is_clean` 失败 | 按既有格式登记为受审例外（写明理由：组件回退时密码必须被 URL 转义并加引号） |
| `scripts/secret_scan.py` | 裸跑不带 `--allowlist` 时有 25 条受审夹具命中，与 CI（显式传 allowlist）结论不一致；另有 ruff F841 | `main()` 未显式指定时默认读取仓库内 allowlist（`--allowlist /dev/null` 可看原始命中）；删除未使用的 `clean_root` |
| `agent_platform/web/static/*` | `pnpm build` 会重写仓库跟踪的构建产物，fe 分支未重新打包，导致构建后工作区脏 | 提交本次构建产物，使 `pnpm build` 幂等 |

## 四、门禁实际输出

运行环境：Python 3.13.5（`uv` venv，装 `requirements-platform` + `pytest` + `pytest-asyncio`）、pytest 9.1.1、ruff 0.17.6、Node v22.23.4、pnpm 9.15.9。本机无 PostgreSQL/Redis/MinIO/Docker 服务，GitHub Actions 未触发。

| 门禁 | 命令 | 结果 | 退出码 |
|---|---|---|---|
| 后端测试 | `python -m pytest -q` | `2346 passed, 442 skipped, 3 warnings, 640 subtests passed in 47.36s` | 0 |
| 测试清单 | `python scripts/check_test_inventory.py` | `collected=2788 files=478 baseline=2700` | 0 |
| Ruff | `git ls-files '*.py' \| xargs ruff check` | `All checks passed!`（877 个 tracked .py） | 0 |
| 迁移指纹 | `python3 scripts/validate_migrations.py --directory agent_platform/storage/postgres --duplicate-baseline agent_platform/storage/postgres/migration_duplicates.baseline.json` | `valid=true`、`migration_count=137`、`verified_checksum_count=137`、`duplicate_group_count=26`、`accepted_duplicate_group_count=26`、`duplicate_baseline_group_count=26`、`issues=[]` | 0 |
| 密钥扫描 | `python3 scripts/secret_scan.py` | `secret scan: 0 finding(s) in 825 file(s)` | 0 |
| 前端安装 | `pnpm install --frozen-lockfile` | Done in 1.8s | 0 |
| 前端类型 | `pnpm typecheck` | `tsc -b --pretty` 无输出 | 0 |
| 前端 lint | `pnpm lint` | eslint 通过 + `All matched files use Prettier code style!` | 0 |
| 前端单测 | `pnpm test` | `Test Files 35 passed (35)`、`Tests 202 passed (202)` | 0 |
| 前端构建 | `pnpm build` | `✓ built in 6.31s`（仅有 >500kB chunk 提示） | 0 |
| README legacy | `grep -c` 四个字符串 | `agency.py`=0、`console.py`=0、`listener.py`=0、`legacy/`=0 | 0 |

补充：`python -m unittest tests.test_secret_scan` 通过（9 个用例 + 自检 11 条规则）；`git grep '^<<<<<<<'` 无冲突残留。

## 五、与预期的差异：迁移 137 而非 136

预期「136 个迁移、136 个指纹、26 组重复」，实测 137/137/26，`issues=0`。

证据：
- `main=4ef79d3` 的 `agent_platform/storage/postgres/*.sql` 为 135 个；ops 分支未增删（135）。
- backend 分支新增 2 个且各自带 `.sha256`：`111_finance_ledger.sql`（B1-06a 财务表）与 `112_approval_execution_binding.sql`（B1-04 审批执行绑定），135+2=137。
- 26 组重复编号（`accepted_duplicate_groups`）与预期一致，未新增重复编号。

判定：137 是六分支合并后的正确增量，136 应为预期值笔误（少算一个新增迁移）。未删除任何迁移来凑数。

## 六、未验证项

- 真实 PostgreSQL 16 / Redis 7 / MinIO / Vault 集成用例：本地无服务，按既有逻辑 skip（442 条 skipped 中的一部分），未做真实联调。
- 本机无 `psql`：`test_postgres_migration_script.py` 相关用例按 `skipUnless(shutil.which("psql"))` 跳过。
- Playwright `pnpm test:e2e` 未执行（需要起服务与浏览器），本次只跑 vitest。
- GitHub Actions 未触发，`ci.yml` 及 ops 两个新 workflow 只做了本地命令级复现。
- CI 矩阵为 Python 3.11/3.12，本机为 3.13；`requirements-platform.txt` 中 `cryptography>=50,<51` 在 3.13 不可安装（PyPI 最高 49.0.0），本次以 `cryptography>=45` 装通，其余依赖按文件版本安装。

## 七、复跑方式

```bash
# 取得集成分支
git bundle verify b1-integrated.bundle
git fetch b1-integrated.bundle refs/heads/release/b1-integration:release/b1-integration
git checkout release/b1-integration

# 后端门禁
pip install -r requirements-platform.txt -r requirements-knowledge-parsers.txt \
            -r requirements-harness-strands.txt -r requirements-test.txt
python -m pytest -q
python scripts/check_test_inventory.py
git ls-files '*.py' | xargs ruff check
python3 scripts/validate_migrations.py \
  --directory agent_platform/storage/postgres \
  --duplicate-baseline agent_platform/storage/postgres/migration_duplicates.baseline.json
python3 scripts/secret_scan.py

# 前端门禁
cd frontend && pnpm install --frozen-lockfile && pnpm typecheck && pnpm lint && pnpm test && pnpm build
```

## 八、交付物与边界

- bundle：`/trae/shared/agv2_97aefa46765db07bebf1b8c2662c558a7332def2/b1-handoff/integration/b1-integrated.bundle`（仅含 `refs/heads/release/b1-integration`）。
- 未推送远端、未改动 `main=4ef79d3`、未 force push。
- 原六条来源分支的 bundle 与共享盘目录未做任何写入或修改。
