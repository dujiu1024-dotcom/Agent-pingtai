# AI 原生运行底座 · Agent Platform

面向软件公司的 **AI 原生运行底座**：多租户、可私有部署、工具安全、可灰度迁移。
装上底座 + 加一个行业 Agent = 一个可交付的 AI 产品。

> **一句话**：一套底座装进客户环境，软件公司贴自己的品牌、加自己的行业 Agent，就是一个企业级就绪的 AI 产品。

---

## 它是什么

一套跑在生产、经过治理的 **Agent 运行平台**，不是 demo 框架。软件公司负责找客户、装平台、加行业 Agent、做交付；底座提供 Agent 运行、工具安全、多租户、审计、配额、可观测等企业级能力。

**12+ 能力域**：多租户与身份 / Agent 运行时 / 工作流编排 / 共享认知黑板 / 工具安全网关 / 知识库与检索 / 记忆与上下文 / 评测治理 / 配额与成本 / 可观测 / 事件与可靠性 / 扩展机制。

---

## 快速开始（本地开发）

前置条件：

- Python **3.11+**（CI 覆盖 3.11 / 3.12）
- Docker 与 Docker Compose v2（只有启动本地 PostgreSQL / Redis / MinIO 时需要）

### 1. 依赖安装

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -U pip
python3 -m pip install -r requirements-platform.txt
```

飞书监听进程的额外依赖单独安装：`python3 -m pip install -r requirements-listener.txt`。

### 2. 配置 `.env`

```bash
cp .env.example .env
chmod 600 .env
```

必填项（把 `.env.example` 里的 `REPLACE_*` 换成随机值）：

- `POSTGRES_PASSWORD`、`REDIS_PASSWORD`、`MINIO_ROOT_PASSWORD`
- `ALLOWED_ORIGINS`：必须是**精确的 https 来源**，端口与 `PLATFORM_API_PORT` 一致；写成 http 会在启动时被拒绝

按需填写模型供应商（`OPENAI_API_KEY` / `SENSENOVA_API_KEY` / `OPENAI_BASE_URL` / `OPENAI_MODEL`）。`.env` 不提交、不导出、不外发。

### 3. 启动本地基础设施

```bash
./start.sh    # PostgreSQL + Redis + MinIO，健康检查通过后返回
./stop.sh     # 停止容器，保留数据卷
```

`./start.sh` **只起基础设施，不包含 API 与 worker**。

### 4. 启动 API

```bash
set -a && source .env && set +a
python3 -m uvicorn deploy.local_app:app --host 127.0.0.1 --port 8080
```

工作目录必须是仓库根（`deploy.local_app` 需要能导入 `agent_platform`）。

### 5. 验证

```bash
curl -fsS http://127.0.0.1:8080/health/live
curl -fsS http://127.0.0.1:8080/health/ready
```

`/health/live` 用于存活判断；`/health/ready` 在依赖（PostgreSQL / Redis）就绪后才返回 200。

### 一次真实执行记录（2026-12-15，本仓库沙箱）

```text
$ python3 --version
Python 3.13.5

$ python3 -m venv /tmp/clean-venv && source /tmp/clean-venv/bin/activate
$ python3 -m pip install -U pip
Successfully installed pip-25.1.1

$ python3 -m pip install -r requirements-platform.txt
ERROR: Could not find a version that satisfies the requirement cryptography<51,>=50
ERROR: No matching distribution found for cryptography<51,>=50
# 本沙箱默认 pip 镜像最高只有 cryptography 49，属于镜像滞后，不是仓库问题

$ python3 -m pip install -i https://pypi.org/simple -r requirements-platform.txt
cryptography 50.0.2 | uvicorn 0.57.0 | fastapi 0.168.1

$ python3 -m uvicorn deploy.local_app:app --host 127.0.0.1 --port 8080
（应用导入成功并开始启动；随后在连接数据库时退出）
psycopg.OperationalError: connection failed: connection to server at "127.0.0.1",
port 5432 failed: Connection refused
```

如实说明：本轮沙箱**没有 Docker**（`docker` 命令不存在），第 3 步 `./start.sh` 未执行，因此 `/health/live` 返回 200 未在此环境验证。
依赖安装（第 1 步）已实测成功；启动链路（第 4 步）已验证到「应用可导入、可启动、仅缺 PostgreSQL」这一段。
在有 Docker 或已有 PostgreSQL 的机器上，按 1 → 2 → 3 → 4 → 5 顺序执行即可完成端到端验证。

---

## 目录结构

```text
agent_platform/      平台本体（HTTP 入口 api/app.py）
  ├─ identity/       多租户、RBAC、服务账号、资源范围
  ├─ runtime/        Agent Runtime（Harness 适配层）
  ├─ blackboard/     共享认知黑板
  ├─ gateway/        工具安全网关
  ├─ workflows/      工作流编排（LangGraph）
  ├─ extensions/     扩展机制（行业 Agent 打包）
  ├─ deployment/     部署与迁移（expand/contract、备份恢复）
  ├─ switching/      租户灰度切换
  ├─ storage/postgres/  PostgreSQL 迁移脚本 + .sha256 指纹
  ├─ events/         事件可靠性（Outbox、Redis Streams）
  ├─ quotas/         配额与成本
  ├─ observability/  可观测（Langfuse）
  └─ sdk/            版本化 API 的同步 SDK
deploy/              本地与生产编排、ASGI 入口 local_app.py、运维手册
frontend/            React 18 + TypeScript + Vite 控制台（独立工程）
scripts/             发布闸门、备份恢复、迁移与密钥校验脚本
docs/                架构、部署、安全等文档
agents/<角色>/ROLE.md  Agent 角色定义
company/公司宪法.md    最高优先级规则
tests/               单元测试
```

---

## 前端控制台

`frontend/` 是独立工程，构建产物由后端 `web` 路由挂载。

```bash
cd frontend
pnpm install          # Node ≥ 20.19，pnpm 9.15.9
pnpm dev              # 本地开发
pnpm build            # 构建
pnpm lint && pnpm typecheck && pnpm test
```

---

## 单元测试

```bash
# 完整套件（CI 使用同一条命令）
python -m pytest -q
```

测试入口统一为 pytest：`unittest discover` 已废弃，CI 各 job 与本文命令一致。首次运行先装依赖：

```bash
# 有平台依赖的环境（与 CI 一致）
python -m pip install -r requirements-platform.txt -r requirements-knowledge-parsers.txt -r requirements-harness-strands.txt -r requirements-test.txt
# 只有标准库的环境：只能收集纯标准库用例，其余模块因缺少 fastapi/psycopg/redis 等会在收集期报错
python -m pip install -r requirements-test.txt
```

没有平台依赖时，可用 `python -m pytest -q tests/test_identity.py` 这类显式子集验证纯标准库用例；跳过与失败原因以 pytest 输出为准，不以 `--ignore` 静默隐藏。

---

## 代码检查

与 CI 使用同一条命令，检查全部 tracked Python 文件，退出码 0 即通过：

```bash
git ls-files '*.py' | xargs ruff check
```

---

## 部署与运维

| 主题 | 位置 |
|---|---|
| 生产编排（API / worker） | `deploy/production.compose.yaml` |
| 生产环境变量模板 | `deploy/.env.production.example` |
| 运维手册（发布、回滚、备份） | `deploy/OPERATIONS.md` |
| 灾难恢复演练 | `docs/disaster-recovery-runbook.md` |
| 发布闸门 | `scripts/release_gate.py` |
| 数据库迁移执行 | `scripts/migrate_postgres.sh`、`scripts/downgrade_postgres.sh` |
| 备份 / 恢复 | `scripts/backup_platform.sh`、`scripts/restore_platform.sh` |

生产与本地配置必须分开：本地用 `.env`，生产用 `deploy/.env.production.example` 派生并由密钥管理注入，不把生产值写进仓库。

---

## 安全与密钥

- 仓库内**不留明文密钥**：飞书 App Secret、模型 API Key、多维表格 token 一律由环境变量注入。
- 本地自查与 CI 同款命令：

```bash
python3 scripts/secret_scan.py --self-test
python3 scripts/secret_scan.py --allowlist scripts/secret_scan_allowlist.txt
```

- 轮换流程、责任人与验证方式见 [密钥轮换清单](docs/security/secret-rotation-checklist.md)。

---

## 数据库迁移指纹

每个 `agent_platform/storage/postgres/*.sql` 都必须有同名 `.sha256` 旁车文件；历史重复编号冻结在基线里，只减不增。

```bash
python3 scripts/validate_migrations.py \
  --directory agent_platform/storage/postgres \
  --duplicate-baseline agent_platform/storage/postgres/migration_duplicates.baseline.json
```

新增迁移缺指纹、新增重复编号、基线陈旧都会让检查失败（CI：`.github/workflows/migration-fingerprint.yml`）。

---

## 出问题时

| 现象 | 处理 |
|---|---|
| 启动报 `ALLOWED_ORIGINS` 相关错误 | 改成精确的 `https://host:port` 来源，不要写 http 或 `*` |
| 启动报 `connection refused` | 本地基础设施没起：`./start.sh`；或检查 `POSTGRES_HOST` / `REDIS_HOST` |
| `/health/ready` 不是 200 | 依赖未就绪：确认 PostgreSQL、Redis 健康，再查服务日志 |
| 迁移校验报 `missing_checksum` | 给新迁移补 `.sha256`：`sha256sum x.sql > x.sql.sha256` |
| 迁移校验报 `duplicate_number_new` | 新迁移复用了已有编号，改成新的三位编号 |
| 密钥扫描命中 | 删掉明文密钥改用环境变量；只有测试夹具可进 `scripts/secret_scan_allowlist.txt` |

---

## 渠道合作

这套底座面向**软件公司**开放渠道合作：你们有行业客户与 know-how，我们提供跑得起来的 AI 原生底座。装上就是新产品，交付可复制，企业级就绪。
