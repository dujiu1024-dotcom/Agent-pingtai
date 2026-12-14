# Agent-pingtai 发布与环境评审（只读审查）

> 审查范围：`.github/workflows/`、`deploy/`、`scripts/`、相关配置样例与文档；不改代码、不提交。
> 基线：`refs/heads/trae/agent-d5b71bcaa900574b`，HEAD `9964492`，工作区 clean。
> 说明：本仓库是浅克隆（`git rev-list --count HEAD` = 1），无法追溯密钥引入时间与历史变更。

---

## 结论先行

1. **发布链路目前"红且不可达"，不是可信闸门。** 11 条 workflow 中有 5 条引用了仓库里不存在的 18 个文件（13 个测试模块 + 5 个脚本）：`ci.yml` 的 `identity-focused`、`platform-release-gate.yml` 的两个 e2e 任务、`platform-integration.yml`、`frontend-cutover-contract.yml` 都会在启动阶段失败。最终证据任务 `production-release-evidence` 只在 `workflow_dispatch` 触发且 `needs` 这两个必红任务，因此**永远不会执行**，`release_gate.py` 实际上没有被任何 CI 路径强制。
2. **P0 安全事件：仓库 HEAD 明文提交了真实可用的模型密钥与飞书应用密钥。** `deploy/service/com.fde.platform.plist:71,75`、`deploy/service/com.fde.feishu-listener.plist:49` 含同一个 `sk-EdnE…NFO4` 模型 Key；后者 `:45` 还含 `FEISHU_APP_SECRET`（`saek…cQ1j`）；`com.fde.platform.plist:61,63` 还含个人邮箱与数据库连接串。任何有仓库读权限的人即可消耗计费额度或操作飞书。必须**先轮换密钥**，再清历史。
3. **本地路径换机即坏，且 `./start.sh` 与 `deploy/` 的 `.env` 约定互相冲突。** `start.sh:5` 读仓库根 `.env`，而 `deploy/compose.yaml:10-12` 的报错文案、`deploy/.env.example:1`、`scripts/platform_ops.sh:6`、`scripts/deploy_infrastructure.sh:6`、`scripts/release_upgrade.sh:4` 都指向 `deploy/.env`。按 `deploy/.env.example` 配置后直接 `./start.sh` 会报 "Missing /repo/.env"。
4. **`deploy/local_app.py` 在非 macOS 上默认跑不通。** 默认对象目录写死 `/Users/longyi/.fde-local-data/files`（`deploy/local_app.py:12-14`），而 `LocalFileObjectStorage.__init__` 在**导入期**就 `mkdir`（`deploy/local_storage.py:16-18`）；Linux 非 root 用户会直接 `PermissionError`，uvicorn 起不来。只有显式设置 `LOCAL_OBJECT_STORAGE_DIR` 才可运行。
5. **备份脚本设计合格但无法在本沙箱演练，数据库回滚实际不可用。** 135 个迁移、0 个 `.down.sql`，`scripts/downgrade_postgres.sh` 对全部迁移都会在 `:21-25` 退出；`scripts/release_upgrade.sh:101` 调用的 `scripts/check_migrations.sh` 不存在，`--check`/`--apply` 直接失败。当前沙箱无 `docker/age/pg_dump/pg_restore/psql/redis-cli/mc`，只能做静态核对。

---

## 一、流水线清单（11 条 Actions）

仓库无分支保护/环境审批的"代码化"配置，因此"失败拦住什么"取决于 GitHub 侧设置，仓库内无法验证；下表按设计意图说明。

| # | 文件 | 触发条件 | 做什么 | 失败会拦住什么 | 现状（静态判定） |
|---|---|---|---|---|---|
| 1 | [ci.yml](.github/workflows/ci.yml) | PR、push `main`、手动 | 变更分类 → identity 单测(3.11/3.12)、offline-policy、hybrid control-plane、lint、mypy、`unittest discover` 全量、调用 integration workflow | PR 必过检查 / main 回归 | **必红**：`:102-105` 引用 `tests.test_legacy_identity_audit/revoke/migration`，三文件均不存在；`:184` 全量 discover 会跑到 `tests/test_issue_16_a_16_03_delivery_readiness.py:64` 与 `tests/test_issue_17_a_17_03_delivery_readiness.py:48`，二者断言 `scripts/check_migrations.sh` 存在，该文件缺失 |
| 2 | [platform-release-gate.yml](.github/workflows/platform-release-gate.yml) | PR、push `main`、手动（需传 evidence JSON） | 变更分类 → e2e 安全/集成（PG+Redis service、备份工具、switch 性能与回滚）→ focused unit → **production evidence 校验** | 候选发布 | **必红且闸门不可达**：`:130` `scripts/issue_666_l4_t08_staging_drill.py`、`:154` `switch_core_acceptance.py`、`:155` `benchmark_switch_performance.py`、`:224` `verify_switch_l4_t07_acceptance.py` 均不存在；`:145-153` 引用 9 个不存在的测试（665 系列 7 个、666 系列 1 个、`test_migration_batches`）；`:273` evidence 任务仅 `workflow_dispatch`，且 `needs` 上述必红任务 → 永远 skipped |
| 3 | [platform-integration.yml](.github/workflows/platform-integration.yml) | 仅 `workflow_call`（被 ci.yml 调用） | 起 PG/Redis/Vault service，跑 15+ 集成测试、666 staging drill | 集成回归 | **必红**：`:72` 缺脚本，`:66-69` 缺 `test_issue_665_s_665_03/04`、`test_issue_666_a_666_06`、`test_legacy_identity_migration` |
| 4 | [frontend-ci.yml](.github/workflows/frontend-ci.yml) | `frontend/**`、`.nvmrc`、自身；PR/push/手动 | pnpm 安装 → vitest → eslint+prettier → tsc → build → parallel build 隔离校验 → Playwright E2E（desktop/tablet/mobile）+ auth-cutover | 前端合入 | 结构正常；`--no-frozen-lockfile`（`:42,99`）放弃锁文件一致性；E2E 依赖 `vars/secrets`（`:66-72`），未配置时是否能跳过未在本仓库声明 |
| 5 | [dependency-audit.yml](.github/workflows/dependency-audit.yml) | PR、push `main`、手动 | pip-audit 3 个 requirements | 依赖漏洞 | 与 #6 **重复**；`:14-17` 注释写"Never cancel in-progress runs"，实际 `cancel-in-progress: true`，自相矛盾 |
| 6 | [dependency-security.yml](.github/workflows/dependency-security.yml) | PR、push `main`、每周一 cron、手动 | pip-audit 仅 `requirements-platform.txt` | 同上 | 与 #5 重复且覆盖更窄；同样的注释/配置矛盾（`:18-19`） |
| 7 | [security-focused.yml](.github/workflows/security-focused.yml) | **仅 PR**、手动 | 13 个安全/审批/隔离单测 | PR 安全回归 | **push `main` 不触发**（`:3-5`）→ 直接推 main 可绕过；同样的注释/配置矛盾（`:12-15`） |
| 8 | [harness-benchmark-poc.yml](.github/workflows/harness-benchmark-poc.yml) | 路径过滤（benchmark 源码/测试/自身/pyproject） | 5 个 harness 测试 + ruff + mypy | 该模块回归 | 引用文件齐全（`:6-14` 均存在）；`:22-23` 同样注释与 `cancel-in-progress: true` 矛盾 |
| 9 | [quality-capacity-baseline.yml](.github/workflows/quality-capacity-baseline.yml) | 路径过滤 | C-21-04 回归 + 离线基线 + 产物上传（`if-no-files-found: error`） | 容量基线回归 | 引用齐全，可执行 |
| 10 | [frontend-cutover-contract.yml](.github/workflows/frontend-cutover-contract.yml) | 路径过滤（含 `scripts/frontend_cutover_policy.py`、`tests/test_frontend_cutover_policy.py`） | 单测校验回滚决策契约 | 前端切流契约 | **僵尸**：两个触发文件都不存在，workflow 永不触发；手动 dispatch 也因 `:33` 测试模块缺失而失败 |
| 11 | [zombie-run-pruner.yml](.github/workflows/zombie-run-pruner.yml) | 每 30 分钟 cron、手动 | 取消"分支已删"或"超过 120 分钟"的 in-progress run，保护 open PR 分支 | 不阻塞（维护性质） | 逻辑可用；与 `scripts/prune-zombie-runs.sh` **功能重复**，而该脚本用 BSD `date -j`（`prune-zombie-runs.sh:45`），Linux 上返回 0，age 判定静默失效 |

### 僵尸 / 重复结论

- **僵尸**：`frontend-cutover-contract.yml`（触发文件不存在，永不运行）。
- **名义存在但必然失败**：`ci.yml` 的 `identity-focused`/`test`、`platform-release-gate.yml` 的两个 e2e、`platform-integration.yml`。
- **重复**：`dependency-audit.yml` 与 `dependency-security.yml`；`zombie-run-pruner.yml` 与 `scripts/prune-zombie-runs.sh`。
- **覆盖率不足**：`ci.yml:75` 只校验 `ci.yml` 与 `platform-release-gate.yml` 两个 workflow 的 YAML，其余 9 个不在校验范围，新增 workflow 语法错误不会被拦。

---

## 二、发布闸门：逐项检查与有效性判断

### 2.1 `scripts/release_gate.py`（fail-closed 证据校验器）

| 检查项 | 位置 | 是否真检查 | 说明 |
|---|---|---|---|
| `schema_version == 2`（整数） | `:83-84` | 真 | 类型和值都校验 |
| 必填文本字段非空、非模板占位 | `:85-91`, `:24-36`, `:64-70` | 真 | 正则拦截 `replace-with/todo/tbd/changeme/<...>` |
| `environment == production` | `:88-89` | 真 | 字面量比对 |
| `release_owner != release_approver` | `:90-91` | 真 | 只防自审签名重复，不验证身份真实性 |
| `evidence_archive_sha256` 格式 | `:93-95` | 半真 | 只校验 `sha256:<64hex>` **格式**，不下载归档、不重算 |
| `commit_sha` 40 位且与 `--commit-sha` 一致 | `:97-101` | 真 | CI 传入 `$GITHUB_SHA` 时可绑定候选提交 |
| 时间戳 UTC、非未来、≤168h | `:39-61`, `:103-106` | 半真 | 依赖本机时钟；"新鲜度"可被本地改时间绕过 |
| `blockers` 为空数组 | `:108-114` | 真 | 类型与内容都校验 |
| 9 类 `checks` 全部 `status=passed` + owner/evidence_ref + verified_at | `:116-137` | **形同虚设为主** | 全部是**自述字段**：`evidence_ref` 只是字符串，不解析、不校验产物签名 |
| `deployment_preflight` 6 个布尔 + `artifact_digest` 格式 | `:138-150` | 半真 | 摘要只校验格式，**不与任何真实镜像/制品关联** |
| `migration.strategy ∈ {expand_contract, forward_fix}` | `:151-158` | 真 | 枚举限制 |
| `rollback.drill_passed=true` + 策略枚举 | `:159-166` | 半真 | 布尔自述，不读取演练产物 |
| `release_decision == go` | `:168-170` | 真 | 强制结论 |

**关键判断**：这是一个"证据格式与自洽性校验器"，不是"发布事实校验器"。配合 `docs/release/README.md:5` 声称"在 PR/main 上执行 E2E、安全、PG/Redis 集成、性能 smoke、备份恢复契约"，与仓库实际（脚本缺失、evidence 任务只在 dispatch 且被阻塞）**不符**。

### 2.2 其他闸门脚本

| 脚本 | 检查项 | 有效性 |
|---|---|---|
| [validate_migrations.py](scripts/validate_migrations.py) | 迁移命名 `^\d{3}_...sql$`、每文件必须有同名 `.sha256` 边车（`:1-20`, `:38-50`） | **当前不可用且未接线**：仓库 135 个 `.sql`、0 个 `.sha256`，实跑会输出 135 条 `missing_checksum`；`grep .github/workflows` 无任何引用 |
| [release_acceptance_report.py](scripts/release_acceptance_report.py) | 复用 `release_gate.validate_evidence` 渲染 GO/NO-GO | 只读渲染，不新增检查 |
| [validate_production_egress.py](scripts/validate_production_egress.py) | 静态校验 `EGRESS_PROXY_URL`/`EGRESS_ALLOWED_HOSTS` | 只证明配置存在，不能证明防火墙；**未接任何 workflow**（`docs/deployment/production-environment.md:21-28` 要求人工执行） |
| [deploy_infrastructure.sh](scripts/deploy_infrastructure.sh) | 占位符正则（`:35-38`）、`compose config --quiet`（`:41`）、失败自动回滚到 `env-*.success`（`:72-87`） | **真检查**，逻辑完整 |
| [platform_ops.sh](scripts/platform_ops.sh) | `upgrade` 拒绝 `:latest`（`:46-49`）、`verify` 检查 state/health（`:70-99`） | 真检查，但默认只覆盖 `deploy/compose.yaml`（infra），不覆盖 `production.compose.yaml` |
| [start.sh](start.sh) | docker/compose 存在性（`:12-19`）、`config --quiet`（`:22`）、`up -d --wait`（`:23`） | 真检查 |
| 备份链路 | 见第四节 | 加密、校验和、manifest、确认串都是真检查 |

---

## 三、环境可复现性

### 3.1 本地 Compose 与生产 Compose 差异

| 维度 | 本地 `deploy/compose.yaml` | 生产 `deploy/production.compose.yaml` |
|---|---|---|
| 服务集合 | 仅 postgres / redis / minio（`compose.yaml:3-64`） | platform-api / platform-worker + 可选 alerts、evaluation + postgres / redis / minio（`production.compose.yaml:3-303`） |
| 应用进程 | **不启动** API/worker（`start.sh:25` 明确提示） | `uvicorn ${PLATFORM_ASGI_APP}`（`:10-12`）、`python -m ${PLATFORM_WORKER_MODULE}`（`:169-171`） |
| 镜像 | 浮动 tag（`pgvector:pg16`、`redis:7-alpine`、MinIO 固定 release） | 应用镜像强制 `${PLATFORM_API_IMAGE:?}`（`:5`），文档要求 digest 固定 |
| 密钥 | 明文环境变量 `${VAR:?}`（`compose.yaml:10-12,32,51-52`） | Compose secrets 文件挂载 `/run/secrets/*`，应用读 `*_FILE`（`:23,26,29,305-311`） |
| 端口 | 三个依赖均绑 `127.0.0.1`（`compose.yaml:14,34,54-55`） | 依赖 + API 均绑 `127.0.0.1`（`:51,238-239,264-265,292-294`）；worker 不发布端口 |
| 加固 | 无 `cap_drop`/`read_only` | `read_only`、`user 10001`、`cap_drop: ALL`、`no-new-privileges`、`pids_limit`、tmpfs（`:8-9,58-62`） |
| 出网 | 无策略 | 强制 `EGRESS_PROXY_URL`/`EGRESS_ALLOWED_HOSTS`，大小写代理变量（`:32-38`） |
| 健康检查 | 三个依赖有（`compose.yaml:17-22,37-41,58-63`） | 依赖 + API `/health/ready`（`:52-57`） |
| 迁移 | 无 | **无 migrate 服务**：`up -d --wait` 不会建表，迁移靠人工先跑 |

### 3.2 必备环境变量清单

**本地基础设施（`deploy/compose.yaml` 用 `${VAR:?}` 强制，缺一即失败）**
`POSTGRES_DB`、`POSTGRES_USER`、`POSTGRES_PASSWORD`、`REDIS_PASSWORD`、`MINIO_ROOT_USER`、`MINIO_ROOT_PASSWORD`（`compose.yaml:10-12,32,51-52`）。可选：`*_IMAGE`、`*_PORT`、`*_MEMORY_LIMIT`、`*_CPU_LIMIT`。

**本地应用（`deploy/local_app.py` + `agent_platform/production_config.py`）**
- 必需：`ALLOWED_ORIGINS`（`production_config.py:158-163`；localhost 变体放行 `:164-188`）、PostgreSQL（`AGENT_PLATFORM_DSN`/`DATABASE_URL`，或 `POSTGRES_HOST/DB/USER` + `POSTGRES_PASSWORD|_FILE`，`production_config.py:115-136`）、Redis（`REDIS_URL` 或 `REDIS_HOST` + `REDIS_PASSWORD|_FILE`，`:138-156`）。
- 本地专属：`PLATFORM_ASGI_APP=deploy.local_app:app`、`LOCAL_TENANT_ID`、`LOCAL_OWNER_EMAIL`、`LOCAL_OBJECT_STORAGE_DIR`（`deploy/local_app.py:12-20`；`.env.example:41-43`）。
- 运行 Agent 才需要：`SENSENOVA_API_KEY`/`SENSENOVA_API_KEYS` 或 `OPENAI_*`（`deploy/local_runtime.py:79-83`）。

**生产（`deploy/.env.production.example`）**
必需：`PLATFORM_API_IMAGE`、`POSTGRES_DB`、`POSTGRES_USER`、`POSTGRES_PASSWORD_FILE`、`REDIS_PASSWORD_FILE`、`MINIO_ROOT_USER`、`MINIO_ROOT_PASSWORD_FILE`、`ALLOWED_ORIGINS`（必须精确 HTTPS）、`EGRESS_PROXY_URL`、`EGRESS_ALLOWED_HOSTS`。可选：`OBJECT_STORAGE_BUCKET`、`PLATFORM_ASGI_APP`、`PLATFORM_WORKER_MODULE`、`WEB_CONCURRENCY`、`WORKER_CONCURRENCY`、`ALERT_*`、`EVALUATION_*`。

**文档写了但实际无效的变量**
- `AUTH_ENABLED`：`deploy/.env.production.example:40` 与 `docs/deployment/production-environment.md:48` 都说"默认 false"，但 `agent_platform/production_config.py:68-74` 规定只要出现且不为 true 就抛 `ProductionConfigurationError`；同时 `production.compose.yaml` 的 `platform-api.environment` **完全没有透传** `AUTH_ENABLED`，所以它既不起作用，又会在被透传时导致启动失败。`production.py` 全文无 `AUTH_ENABLED` 读取（grep 无结果）。

### 3.3 启动顺序

- **本地**：`cp .env.example .env` → `./start.sh`（`config --quiet` → `up -d --wait`，等三个健康检查）→ 手工起 API。但 **README 没有给出 API 启动命令**：全仓只有 `docs/architecture/C4_MODULE_COVERAGE_AUDIT.md:708` 提到 `deploy/local_app.py`，没有任何 `python -m uvicorn deploy.local_app:app` 的可执行文档；`README.md:22-49` 仍在教 `python3 agency.py init`，而 `agency.py` 已不在仓库。
- **生产**：建 secret 文件 → `.env.production` → `docker compose config` → **先** `scripts/migrate_postgres.sh` → `up -d --wait`（`deploy/OPERATIONS.md:76-91`）。问题：Compose 只保证 API/worker 在依赖 healthy 后启动，**不保证迁移已执行**；且 `docs/deployment/production-environment.md:56` 明确"默认 readiness 只检查 Redis"，所以 `/health/ready` 返回 200 不能证明 schema 已迁移。

### 3.4 `.env` 位置冲突（可复现性硬伤）

| 使用方 | 读取路径 | 证据 |
|---|---|---|
| `start.sh` / `stop.sh` | 仓库根 `.env` | `start.sh:5`、`stop.sh:5` |
| `deploy/compose.yaml` 报错文案 | `deploy/.env` | `compose.yaml:10-12` |
| `deploy/.env.example` 指引 | 复制到 `deploy/.env` | `deploy/.env.example:1-2` |
| `scripts/platform_ops.sh` | `deploy/.env` | `platform_ops.sh:6` |
| `scripts/deploy_infrastructure.sh` | `deploy/.env` | `deploy_infrastructure.sh:6` |
| `scripts/release_upgrade.sh` | `deploy/.env` | `release_upgrade.sh:4` |
| `scripts/backup_platform.sh` | `deploy/.env` | `backup_platform.sh:7` |

结论：按 `deploy/` 目录的说明配置，`./start.sh` 会失败；按 README 根 `.env` 配置，`platform_ops.sh`/`release_upgrade.sh` 会失败。两套约定必须二选一。

### 3.5 `./start.sh` 与 `local_app.py` 在非 macOS 能否跑通

- **`./start.sh`：可以**（前提是有 Docker + Compose v2）。脚本只用 bash 与 `docker compose`，路径全部由 `BASH_SOURCE` 推导（`start.sh:4-6`），无 macOS 依赖。本沙箱无 `docker`（`command -v docker` 为空），无法实跑。
- **`local_app.py`：默认不行，显式配置后可以。**
  - 默认对象目录 `/Users/longyi/.fde-local-data/files`（`local_app.py:12-14`）在 Linux 上不存在；`LocalFileObjectStorage.__init__` 在 import 期 `mkdir(parents=True)`（`local_storage.py:16-18`）→ 非 root 直接 `PermissionError`，API 无法导入。
  - 即使设了 `LOCAL_OBJECT_STORAGE_DIR`，`agent_platform/tools/registry_tools.py:562` 仍把财务台账写死到 `/Users/longyi/FDE工程/finance`（`:573` 拼接），调用该工具会失败。
  - `agent_platform/knowledge/ollama.py:98-101` 的二进制探测包含 `/opt/homebrew/bin/ollama`，但 `shutil.which` 优先，Linux 有 ollama 时可用。
  - `deploy/service/` 的 3 个 plist、`fde-service.sh`、`watchdog.sh`、`git-sync.sh`、`run_feishu_listener.sh` 全部是 macOS launchd / `/Users/longyi` 绑定（`com.fde.platform.plist:15,20,29,31,80-91`、`git-sync.sh:6`、`run_feishu_listener.sh:4`），**与 Docker 路径并行且互不知晓**，属于第二套"僵尸部署方式"。

### 3.6 生产可复现性短板

- 生产镜像回落本地 builder：`agent_platform/production.py:1188-1199` 在找不到 entry point 时回退 `deploy.local_runtime.build_run_execution`；而生产 compose 只设了 `AGENT_PLATFORM_REQUIRE_RUN_EXECUTION=true`，没有注入 `SENSENOVA_*`。结果：**进程能启动，Run 一执行就报"未配置 SENSENOVA_API_KEYS"**（`deploy/local_runtime.py:83`），"require"语义被绕过。
- 调度器默认开启：`production.py:1107-1110` 在 `SCHEDULER_ENABLED` 缺省时启动后台调度，而 `production.compose.yaml:17` 设 `WEB_CONCURRENCY=2` → 每个 API 进程各起一套调度循环。
- `frontend-ci.yml:42,99` 的 `--no-frozen-lockfile` 让依赖解析可漂移，削弱可复现性。

---

## 四、备份与回滚

### 4.1 备份链路（设计合格）

- 编排器 [backup_platform.sh](scripts/backup_platform.sh)：按 `BACKUP_COMPONENTS` 选择组件（`:8,97-104`），组件失败即整体失败（`set -e`），最后按 `deploy/backup-policy.json` 执行保留期清理（`:76-95`）。
- 四个组件脚本均：`age` 加密 → `.sha256` 边车 → JSON manifest（最后发布）→ `chmod 600`：
  - PostgreSQL `backup_postgres.sh:25-33`
  - Redis `backup_redis.sh:34-56`
  - MinIO `backup_object_storage.sh:34-58`
  - 配置 `backup_platform_config.sh:38-84` / 编排器内联 `backup_platform.sh:22-64`
- 校验器 [verify_platform_backups.py](scripts/verify_platform_backups.py)：校验文件名/边车/摘要/manifest 格式（`:87-120`），`--decrypt` 时进一步用 `pg_restore --list`、`redis-check-rdb`、tar 安全检查（`:65-85`）。
- 集合编排 [run_platform_backup.py](scripts/run_platform_backup.py)：要求四个组件都是"本轮新产物"，并记录快照偏差（`:27-32`, `:63-70`）。
- 恢复编排 [restore_platform.sh](scripts/restore_platform.sh)：强制 `RESTORE_ORDER_CONFIRM`（`:7-11`）、`RESTORE-READY` 标记（`:17-20`）、三类产物齐全（`:32-40`），按 **PG → Redis → 对象** 顺序恢复（`:42-49`）。

### 4.2 能不能演练

**脚本层面可以，仓库内不能自动演练。** 证据：

- `tests/test_backup_recovery_scripts.py:8-10` 被 `skipif(True)` 永久跳过（注释："requires docker daemon and deployment artifacts not available locally"）。
- CI 里唯一的"恢复演练"是 `platform-release-gate.yml:128-132` 与 `platform-integration.yml:70-74` 调用的 `scripts/issue_666_l4_t08_staging_drill.py`，**该脚本不存在** → 没有真实演练。
- 沙箱缺工具：`docker`、`age`、`pg_dump`、`pg_restore`、`psql`、`redis-cli`、`redis-check-rdb`、`mc` 全部缺失（`command -v` 实测），也没有任何 `.age` 产物（`backups/` 被 `.gitignore:44` 忽略）。因此本次**无法实际执行备份/恢复**，只能确认脚本逻辑。

**有环境时的最小演练步骤**（建议写进 `deploy/BACKUP_POLICY.md` 的执行段）：

1. 生成 age 身份对，公钥进 `AGE_RECIPIENT`，私钥离线保存。
2. 停写（停 API/worker），记录时间窗 → `BACKUP_COMPONENTS=postgres,redis,objects,config AGE_RECIPIENT=... PG_DSN=... ... scripts/backup_platform.sh`。
3. `python scripts/verify_platform_backups.py --backup-dir backups --decrypt` 必须全 PASS。
4. 在隔离库执行 `CONFIRM_RESTORE=RESTORE-PLATFORM-DATABASE BACKUP_FILE=... PG_DSN=<隔离库> scripts/restore_postgres.sh`。
5. 记录实测 RPO/RTO（`scripts/disaster_recovery.py` 可校验记录格式，`deploy/disaster-recovery-policy.json:9-37` 给出目标值），失败项不得写进 release evidence。

### 4.3 回滚路径是否明确

| 层面 | 路径 | 状态 |
|---|---|---|
| 基础设施配置 | `deploy_infrastructure.sh:72-87` 失败自动回滚到最近 `env-*.success`；`rollback_infrastructure.sh:8-33` 手动指定 `ROLLBACK_SNAPSHOT` | **可用**，有 `realpath` 防越界、`chmod 600`、失败再恢复当前 env |
| 应用配置 | `release_upgrade.sh:73-88` `--rollback` 交换 `previous-success`/`latest-success` 指针 | **部分可用**：`--rollback` 不经过缺失脚本，但要求先有一次成功 `--apply` 产生指针 |
| 应用升级 | `release_upgrade.sh:89-130` `--check`/`--apply` | **不可用**：`:101` 调 `scripts/check_migrations.sh`（不存在）→ 立即失败；且默认 `RELEASE_COMPOSE_FILE=deploy/compose.yaml`（`:5`）是**基础设施 compose**，不是 `production.compose.yaml`，用它"升级应用"名不副实 |
| 数据库 | `downgrade_postgres.sh` | **不可用**：要求同名 `.down.sql`（`:21-25`），仓库 135 个迁移 **0 个 down 文件**；实际只能 `restore_postgres.sh` 整库恢复或 forward-fix |
| 迁移 | `migrate_postgres.sh` | 可用：advisory lock（`:17`）、逐文件校验和台账（`:63-82`）、filename 契约（`:30-33`）全部合规（135/135 文件名匹配） |

**结论**：配置层回滚清楚且可执行；应用层被缺失脚本卡死；数据库层只能整库恢复。`docs/release/README.md:27` 禁止把 destructive down migration 当回退，与"0 个 down 文件"的现实一致，但 `deploy/RELEASE_UPGRADES.md:49-56` 的 `--rollback` 描述容易被误读为"能回退数据库"，实际不能。

---

## 五、安全

### 5.1 风险清单（按优先级）

| 优先级 | 风险 | 证据 | 后果 | 本沙箱能否验证 |
|---|---|---|---|---|
| **P0** | 明文模型密钥入库 | `deploy/service/com.fde.platform.plist:71,75`、`deploy/service/com.fde.feishu-listener.plist:49`（`sk-EdnE…NFO4`） | 任何有读权限者可调用 SenseNova/OpenAI 兼容接口并计费；GitHub 上属公开泄露 | **已验证**（`git grep` 命中 HEAD） |
| **P0** | 明文飞书应用密钥入库 | `deploy/service/com.fde.feishu-listener.plist:45`（`FEISHU_APP_SECRET=saek…cQ1j`）、`:46` user_open_id | 可冒充应用收发消息、读取组织数据 | **已验证** |
| **P0** | 个人信息与连接串入库 | `com.fde.platform.plist:61`（邮箱）、`:63`（`postgresql://longyi@localhost...`） | 隐私泄露 + 内网结构泄露 | **已验证** |
| **P1** | 发布闸门不可达 / 必红 | 见第一节；`platform-release-gate.yml:273`、`:145-155` | 没有 CI 强制证据校验，发布靠人工自觉 | **已验证**（文件存在性交叉核对） |
| **P1** | 本地路径硬编码 | `deploy/local_app.py:13`、`registry_tools.py:562`、`deploy/service/*.plist`、`git-sync.sh:6`、`run_feishu_listener.sh:4` | 换机/容器化直接失败 | **已验证**（静态） |
| **P1** | `.env` 双约定 | 见 3.4 | 新人按文档操作必然失败一次 | **已验证** |
| **P1** | 生产回落本地 run builder | `production.py:1188-1199`；`production.compose.yaml` 无 `SENSENOVA_*` | 启动成功、运行失败；"require" 失去意义 | **静态可判定**，无法实跑 |
| **P1** | 数据库回滚不可用 | 0 个 `.down.sql`；`downgrade_postgres.sh:22-25` | 事故时只能整库恢复，RTO 取决于备份 | **已验证**（文件清点） |
| **P2** | `AUTH_ENABLED` 文档/代码/编排三方不一致 | `.env.production.example:40`、`docs/deployment/production-environment.md:48`、`production_config.py:68-74`、`production.compose.yaml:13-38` | 运维误以为关掉了鉴权或反之；透传即启动失败 | **已验证** |
| **P2** | 配置备份把 `.env` 打进包 | `backup_platform.sh:37`（`"$env_relative"`）、`backup_platform_config.sh:38-40` | 备份介质成为密钥载体，依赖 age 私钥离线保管 | 静态确认；无法实跑 |
| **P2** | 调度器多进程重复 | `production.py:1107-1110`、`production.compose.yaml:17` | 重复调度/竞争通知 | 静态判定 |
| **P2** | 缺失 secret 扫描 | 无 gitleaks/pre-commit；`.gitignore:1-2` 仅挡 `.env`/`.env.*`（新增示例文件会被静默忽略） | 同类泄露会再次发生 | **已验证**（仓库无相关配置） |
| **P3** | 重复/僵尸流水线与脚本 | 第一节；`prune-zombie-runs.sh:45`（BSD `date -j`） | 维护成本 + Linux 上判定失效 | **已验证** |

### 5.2 密钥是否可能进仓库

**已经进了，且在当前 HEAD。** `git grep` 在 tracked 文件中命中 3 处模型 Key、1 处飞书 secret；`.gitignore` 只覆盖 `.env`/`.env.*`（`.gitignore:1-2`），对 plist、`.command`、脚本内的硬编码完全没有防护。仓库也没有 gitleaks、secret scanning 或 pre-commit 钩子。

**处置建议（按顺序）**：
1. **先轮换**：SenseNova/OpenAI Key、飞书 `app_secret`；再按日志审计异常调用。
2. 从工作树移除敏感值，改为 `EnvironmentVariables` 从外部注入或读取 `deploy/.env`（plist 支持 `EnvironmentVariables` 但不应写值）。
3. 清理历史需要 `git filter-repo` + 协调强制推送，并通知所有克隆方重新克隆；浅克隆下无法确认引入 commit（`git rev-list --count HEAD` = 1），按"自始泄露"处理。
4. 加 gitleaks（PR + push）与 pre-commit。

### 5.3 生产配置与本地配置是否分离

**基本分离，但有漏洞。** 正面：生产用 Compose secrets 文件（`production.compose.yaml:305-311`）与 `*_FILE` 读取，强制 `${VAR:?}` 缺失即失败（`:5,21-22,31-36`）；本地用明文环境变量；端口全部绑 loopback。反面：两套配置共用同一个仓库与同一批脚本，`deploy/service/` 的 plist 既是"部署产物"又是"密钥仓库"，直接破坏了分离前提；且生产镜像会回落到 `deploy.local_runtime`（本地开发组合）。

---

## 六、验证方式与未验证项

### 已实际执行的静态检查（只读）

| 检查 | 命令/方式 | 结果 |
|---|---|---|
| 工作区干净 | `git status --porcelain` | 无输出（clean） |
| workflow 引用完整性 | 解析 11 个 workflow，比对 `tests.*` 与 `scripts/*` | 13 个测试模块 + 5 个脚本缺失（按文件分布见第一节） |
| Shell 语法 | `bash -n` 覆盖 `start.sh`、`stop.sh`、`scripts/*.sh`、`deploy/service/*.sh` | 全部通过 |
| Python 语法 | `python3 -m py_compile scripts/*.py` | 全部通过（已清理生成的 `__pycache__`） |
| 迁移清单 | 统计 `agent_platform/storage/postgres/*.sql` | 135 个 SQL，0 个 `.sha256`，0 个 `.down.sql`；文件名 135/135 合规；26 个编号前缀重复（如 `044` 有 4 个） |
| 迁移校验器实跑 | `python3 scripts/validate_migrations.py --directory agent_platform/storage/postgres` | 全部 `missing_checksum` |
| 密钥扫描 | `git grep -nI -E 'sk-[A-Za-z0-9]{20,}'`、`FEISHU_APP_SECRET` | 命中 plist 明文密钥（见 5.1） |
| 工具可用性 | `command -v docker age pg_dump pg_restore psql redis-cli redis-check-rdb mc` | 全部 MISSING；`sha256sum`、`tar`、`python3`、`node`、`pnpm` 存在 |

### 当前沙箱无法验证及原因

| 项 | 原因 | 有环境时怎么验 |
|---|---|---|
| Compose 能否渲染/拉起 | 无 `docker` 与 daemon | `./start.sh`；`docker compose --env-file deploy/.env.production -f deploy/production.compose.yaml config --quiet` |
| 生产 API/worker 健康与迁移顺序 | 无镜像、无私钥文件、无 PG/Redis/MinIO | 按 `deploy/OPERATIONS.md:76-91` 起栈；先迁移后起 API，检查 `/health/ready` 与关键表 |
| 备份/恢复演练 | 无 `age`/`pg_dump`/`pg_restore`/`redis-cli`/`mc`，无产物与 age 身份 | 按 4.2 五步在隔离环境执行并记录 RPO/RTO |
| 前端 `pnpm install`/lint/build/E2E | 无依赖安装（未联网装包）与 Playwright 浏览器 | 本地 `cd frontend && pnpm install --frozen-lockfile && pnpm lint && pnpm typecheck && pnpm build` |
| CI 实际红绿 | 无 GitHub token、无 Actions 运行器 | 推分支观察；重点看 `ci/identity-focused`、`platform-release-gate/e2e-*`、`platform-integration` |
| 生产密钥是否仍有效 | 不应在审查中调用外部计费接口 | 由安全负责人在供应商控制台核对并轮换 |

---

## 七、建议的修复顺序（不改代码，仅排序）

1. **P0** 轮换泄露密钥 → 移除 plist 明文 → 加 secret 扫描 → 协调清史。
2. **P0** 补齐或删除 18 个被引用的缺失文件；如果短期补不齐，先把对应 job/步骤删掉或标记 `continue-on-error` 之外的显式 skip，避免"红着但没人看"。
3. **P1** 统一 `.env` 位置（建议 `deploy/.env`，改 `start.sh`/`stop.sh`，或反向统一并在 compose 文案与文档同步）。
4. **P1** `deploy/local_app.py` 默认值改为相对路径 + 启动时 fail-fast 提示 `LOCAL_OBJECT_STORAGE_DIR`；清理 `registry_tools.py:562` 的绝对路径。
5. **P1** 修复或下线 `release_upgrade.sh`：补 `check_migrations.sh`（或改用 `validate_migrations.py`），默认 compose 指向 `production.compose.yaml`。
6. **P1** 生产入口禁止回落 `deploy.local_runtime`（去掉 `production.py:1188-1199` 的 fallback 或要求显式开关），并注入模型密钥。
7. **P2** 合并 `dependency-audit`/`dependency-security`；把 `security-focused` 加 push 触发；修 `prune-zombie-runs.sh` 的 `date -j`；给 `frontend-ci` 用 `--frozen-lockfile`。
8. **P2** 明确迁移与启动顺序（加一次性 migrate job 或文档强制 gate），并让 readiness 覆盖 PostgreSQL 与对象存储。
