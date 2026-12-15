# C2 Ruff 口径书面结论与门禁定义

> 状态：架构师书面结论（整改方案 C2）
> 日期：2026-12-15
> 结论先行：**当前 `include` 白名单确实让“本地/无参数 ruff”漏掉存量，但没有让 CI 的 changed-files 步骤漏掉被改动的文件。** 现状不是“全量绿”，而是“白名单 117 条红 + 全量 467 条红 + 前端四道门禁全红”。因此不能把当前门禁等同于验收口径。

## 1. 实测结果

环境：本仓库当前检出、Python 3.x、`python3 -m ruff --version` 输出 0.17.6（环境内可用版本，非仓库固定版本）。

### 1.1 无参数 `ruff check`（受 `include` 白名单限制）

```text
$ python3 -m ruff check --statistics
92  E402  module-import-not-at-top-of-file
19  I001  unsorted-imports
 3  E741  ambiguous-variable-name
 2  F841  unused-variable
 1  F401  unused-import
Found 117 errors.
```

### 1.2 全部 tracked `.py`（显式传文件，绕过 include）

```text
$ git ls-files '*.py' | xargs python3 -m ruff check --statistics
265  E402  module-import-not-at-top-of-file
168  I001  unsorted-imports
 14  F401  unused-import
  5  F811  redefined-while-unused
  4  E731  lambda-assignment
  4  F841  unused-variable
  3  E741  ambiguous-variable-name
  2  F541  f-string-missing-placeholders
  1  W293  blank-line-with-whitespace
  1  W292  missing-newline-at-end-of-file
Found 467 errors.
[*] 186 fixable with --fix
```

按顶层目录分布：

| 目录/文件 | 错误数 |
|---|---|
| `tests/` | 444 |
| `agent_platform/` | 14 |
| `deploy/` | 8 |
| `tools/` | 1 |

非测试目录的 23 条错误集中在：

- `agent_platform/`：`api/knowledge_memory.py`（I001/F401）、`feishu/keeper_commands.py`（E741/F841）、`feishu/listener.py`（I001）、`knowledge/postgres_repository.py`（I001）、`memory/__init__.py`（I001）、`models/test_model_adapter_timeout_retry.py`（I001）、`production.py`（I001）、`runtime/execution.py`（I001）、`runtime/workbench_tasks.py`（I001）、`scheduling/feishu.py`（F841）。
- `deploy/`：`local_app.py`、`local_runtime.py`、`local_worker.py` 的 I001/F401/F541/F841。
- `tools/gen_registry.py`：I001。

### 1.3 changed-files 门禁是否漏存量？

CI 的 lint job（`.github/workflows/ci.yml:186-217`）在 PR 中执行：

```bash
git diff --name-only "$BASE_SHA...$HEAD_SHA" -- '*.py' | xargs ruff check
```

ruff 的 `include` 只影响“从目录发现文件”，显式传入的文件仍会检查（除非加 `--force-exclude`）。实测 1.2 节显式传入全部 tracked 文件得到 467 条，远多于 1.1 节的 117 条，证明**被改动的文件不会被 include 漏掉**。

真正的缺口是：

1. **未被改动的存量永远不会被检查**：PR 只碰一个文件，其余 466 条问题继续隐身。
2. **本地与 CI 口径不一致**：本地跑 `ruff check` 只查白名单；CI 查 changed files；两者都不等于“全部 tracked 绿”。
3. **README 没有 ruff 命令**：`README.md:107-111` 只有 unittest，没有 lint 命令，无法形成“README 命令 = CI 命令”。
4. **ruff 版本未固定**：CI `pip install ruff`（`ci.yml:202`、`126`、`152`）安装最新版，规则会随版本漂移；本结论基于 0.17.6，需固定版本后复验。
5. **`include` 有重复项**：例如 `tests/test_prompt_registry_listing.py`、`tests/test_identity_audit_contract.py` 在 `pyproject.toml` 中重复出现，说明白名单是人工维护、易腐化。

## 2. 结论

- `include` 白名单**不是** changed-files 门禁漏掉“已改动文件”的原因；它让“存量未改动文件”和“本地全量检查”漏掉。
- 由于 CI 从未对全部 tracked `.py` 做阻断，**不能声称“全部 tracked .py 绿”**。
- 正确的门禁口径只能是：**README 命令 = CI 命令 = 全部 tracked `.py` 绿 + 前端四道绿**。当前三项均未达成（见第 4 节）。
- 在存量未清零前，不得删除 `include` 直接切全量阻断；否则 CI 会立刻红。必须先清零，再切换口径。

## 3. exclude 清单规则

### 3.1 原则

只允许排除**生成物与依赖目录**。以下目录**永远不得**进入 exclude：

- `agency/`
- `deploy/`
- `scripts/`
- `tests/`
- `agent_platform/`
- `tools/`
- `examples/`
- 根目录 `*.py`（如 `run_bots.py`）

### 3.2 建议配置

删除 `[tool.ruff] include`（`pyproject.toml:14-204`），改为：

```toml
[tool.ruff]
line-length = 100
target-version = "py311"   # 与 requires-python >=3.11 对齐
extend-exclude = [
  # 依赖目录
  ".venv", "venv", "node_modules", "frontend/node_modules",
  # 缓存
  "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache",
  # 构建/产物
  "build", "dist", "frontend/dist", "frontend/coverage", "htmlcov",
  # 打包
  "*.egg-info", ".eggs",
]
```

说明：

- 用 `extend-exclude` 而不是 `exclude`，保留 ruff 内置默认排除，避免误纳入 `.git` 等。
- 不排除 `docs/`（如果有 `.py` 示例也应按代码检查）；当前 tracked `.py` 不包含 docs。
- 不排除 `frontend/`（其中无 tracked `.py`，但保留规则一致性）。
- 排除项必须在 PR 中说明“为什么是生成物/依赖”，禁止以“存量太多”为理由加目录。

### 3.3 目标命令

```bash
# README 与 CI 使用同一条命令
git ls-files -z '*.py' | xargs -0 python3 -m ruff check
```

或等价的：

```bash
python3 -m ruff check $(git ls-files '*.py')
```

两者都必须返回 0。CI 不再按 changed files 条件执行阻断；changed-files 可作为 PR 反馈的快速任务保留，但**不能替代全量门禁**。

## 4. 前端四道门禁现状

“前端四道”定义为 `frontend/` 下：

```bash
pnpm lint
pnpm typecheck
pnpm test
pnpm build
```

E2E（`pnpm test:e2e`）与并行产物校验仍按 `.github/workflows/frontend-ci.yml` 独立执行，不计入这四道。

本次实测（Node 22.23.4，pnpm 9.15.9，`.nvmrc` 要求 20.19.0；Node 版本不一致需在 20.19 复验）：

| 门禁 | 结果 | 主要问题 |
|---|---|---|
| `pnpm lint` | **失败**，20 errors | 未使用变量、`@ts-nocheck`、`frontend/tmp-probe.mjs` 的 `document` 未定义 |
| `pnpm typecheck` | **失败**，15 errors | 未使用变量、`active.data` 可能为 undefined |
| `pnpm test` | **失败**，8 failed / 181 passed（6 个文件） | `/admin/operations` 路由断言、会话解析、办公桌布局、Prompt 深链、大数精度 |
| `pnpm build` | **失败** | `tsc -b` 阶段失败（与 typecheck 同类错误），未进入 vite build |

因此“前端四道绿”当前**不成立**。这不是本轮新引入，而是当前检出基线；任何声称“前端已绿”的交付都必须附 CI run 链接或本地四条命令输出。

## 5. 收敛顺序（低风险 → 高风险）

1. **固定版本与可见化**（不改阻断规则）
   - 在 CI 与 README 固定 ruff 版本（建议先固定 0.17.6，再评估升级）。
   - 增加一个非阻断的“全量 tracked ruff 报告”任务，输出统计，作为清零进度基线。
2. **先清生产目录**（23 条）
   - `agent_platform/` 14 条、`deploy/` 8 条、`tools/` 1 条。
   - 以 `ruff check --fix` 处理 16 条可自动修复项，人工复核 I001/F401/F541/F841。
   - 风险：`deploy/local_runtime.py` 是执行链核心文件，改动仅限 import/未使用变量，不触碰业务逻辑。
3. **再清测试目录**（444 条）
   - `E402` 265 条主要是 `pytestmark` 插在 import 之间；把 import 上移即可，避免 `# noqa` 泛滥。
   - `I001` 168 条批量 `--fix`；`F811/F401/F841` 人工确认是否真未使用。
   - 分批按目录提交，每批附 `git ls-files 'tests/*.py' | xargs ruff check` 的下降数字。
4. **切换门禁**
   - 全量 tracked 为 0 后，删除 `include`，加 `extend-exclude`，CI 改为全量阻断，README 增加同一命令。
   - 此时才可声明“C2 完成”。
5. **前端四道清零**
   - 先修 lint/typecheck 的 15+20 条（多为未使用变量与类型收窄），再修 8 个测试。
   - `frontend/tmp-probe.mjs` 是 tracked 探针文件，若不再需要应删除；若保留必须纳入 lint 配置或改写为 `.mjs` 可识别环境。
   - 全部绿后，CI 四道必须为阻断项。

## 6. 风险与不做什么

- 不使用 `# noqa` 批量压制来“做绿”；每条 `noqa` 必须有规则级理由并在 PR 说明。
- 不把 `agency/`、`deploy/`、`scripts/` 加进 exclude。
- 不通过降低规则集（如去掉 `E402`/`I001`）来换绿；如需调整规则，必须单独评审并说明对存量风格的影响。
- 不在存量未清零时把 CI 改成全量阻断，避免主分支长时间红。
- 不把“前端四道”与 E2E 混为一谈；E2E 仍是发布门禁的一部分。

## 7. 验收证据

- 配置现状：`pyproject.toml:14-204`（include）、`:206-213`（lint 规则）；`ci.yml:186-217`（changed-files）。
- README 现状：`README.md:107-111`（只有 unittest，无 ruff）。
- 本结论的实测命令与数字见第 1、4 节；复验命令：

```bash
python3 -m ruff check
git ls-files '*.py' | xargs python3 -m ruff check --statistics
cd frontend && pnpm lint && pnpm typecheck && pnpm test && pnpm build
```
