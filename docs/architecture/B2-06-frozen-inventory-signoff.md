# B2-06 未挂载模块冻结清单与 CI 检查（签字版 v1.0）

> 状态：**架构签字版 v1.1（2026-12-16）**；本轮只做盘点与设计，不删文件、不写检查脚本代码
> 基线：`14be4ccf77e2f29237e936eb09a78ae039594211`
> 结论：**已拍板通过**——**冻结不删**；已注册但无组件映射的死路由先移除路由/导航，模块保留
> 索引：[B2 契约与冻结清单索引](../plan/B2-CONTRACT-INDEX.md)
> 关联：[B2-01 落地页契约](../frontend/B2-01-landing-page-contract.md)、[B2-02 规则路由边界](B2-02-routing-boundary.md)

## 0. 结论先行

平台里存在三类“已实现但未开放”的资产，数量都不小，且其中一条直接卡住 B2-01 的默认首页：

| 类别 | 数量 | 风险 | 已拍板处置（2026-12-16） |
|---|---|---|---|
| 后端 API 模块有完整 router 实现、但从未挂载到 `app.py` | 15 | 能力写了却没人能用；测试在测“不存在的接口” | **冻结登记，不删**；接线与否另开批次 |
| 前端有完整页面/组件实现、但生产代码零引用 | 24（另 1 个类型声明文件不计） | 体积与维护成本；同类能力可能有两份实现 | **冻结登记，不删**；仅 B2-01 必需的 `QuickStartPage` 走接线 |
| 路由已注册、但没有组件映射（落到占位空态） | 4 | 默认首页 `/workspace/quickstart` 正在其中 | **死路由先移除路由与导航，模块保留**；`/workspace/quickstart` 例外，按 B2-01 接线 |

## 1. 盘点方法（可复现）

盘点只读，未修改任何文件。判定“被导入”的口径：

- 后端：在 `agent_platform/**/*.py` 中检索 `from agent_platform.api.<mod> import` 与 `api/<mod>`；再以 `agent_platform/api/app.py`、`agent_platform/production.py` 的 import 列表为准绳。
- 前端：在 `frontend/src/**/*.{ts,tsx}` 中检索 `from '.../<Name>'` 形式的导入，排除 `*.test.*`；再与 `App.tsx` 的路径映射表比对。

复现命令（基线可直接跑）：

```bash
# 后端：app.py / production.py 实际导入的 api 模块
grep -n "^from agent_platform.api" agent_platform/api/app.py agent_platform/production.py
# 后端：某个 api 模块的全部引用来源
grep -rn "api.idempotency import" --include=*.py .
# 前端：某个组件的非测试引用数（0 即不可达）
grep -rn "QuickStartPage" frontend/src --include=*.tsx | grep -v "\.test\." | grep -v "/QuickStartPage.tsx"
```

口径声明：上述命令是**人工复核口径**；CI 检查必须用 AST/TS 解析（见第 4 节），因为正则会被字符串、注释、动态 import 干扰，两者数字可能相差个位数。

## 2. 后端：未挂载 API 模块（15）

`agent_platform/api/` 共 50 个模块，`app.py` + `production.py` 导入 35 个，其余 15 个没有进入任何生产组装路径。

### 2.1 仅被测试引用（7 个）——最危险，测试在验证“没有出口的接口”

| 模块 | 行数 | 唯一引用来源 |
|---|---|---|
| `agent_platform/api/digital_employees.py` | 134 | `tests/test_digital_employee_api.py:8` |
| `agent_platform/api/evaluation_variants.py` | 73 | `tests/test_evaluation_variants_api.py:9` |
| `agent_platform/api/idempotency.py` | 235 | `tests/test_api_idempotency.py:7`、`tests/test_issue_20_a_20_01_public_api_contract.py:17` |
| `agent_platform/api/knowledge_asset_governance.py` | 142 | `tests/test_knowledge_asset_governance.py:9` |
| `agent_platform/api/knowledge_assets.py` | 151 | `tests/test_knowledge_asset_lineage.py:8` |
| `agent_platform/api/knowledge_catalog.py` | 192 | `tests/test_knowledge_catalog_api.py:8`、`tests/test_issue_14_a_14_02_admin_resource_governance.py:10` |
| `agent_platform/api/prompt_operations.py` | 159 | `tests/test_prompt_operations.py:9` |

注：`idempotency.py` 未挂载意味着**幂等中间件没有接线**，而 B2-05 财务记账的幂等要求依赖同一套语义；这条必须在 B2-05 实现前决定“复用还是新建”。

### 2.2 全仓库零引用（8 个）——纯沉淀代码

| 模块 | 行数 | 说明 |
|---|---|---|
| `agent_platform/api/graph_extraction.py` | 120 | 图谱抽取接口，无任何引用 |
| `agent_platform/api/marketplace.py` | 147 | 市场接口；`agent_platform/marketplace/governance.py` 存在但两者无导入关系 |
| `agent_platform/api/notifications.py` | 82 | 通知接口；告警侧走 `observability/alert_notifications.py`，与此无关 |
| `agent_platform/api/public_contract.py` | 206 | 与已挂载的 `api/contract.py` 并存，易混淆 |
| `agent_platform/api/search.py` | 121 | 全局搜索接口；前端 `/search` 目前是本地检索 |
| `agent_platform/api/supply_chain.py` | 85 | 供应链接口 |
| `agent_platform/api/supply_chain_governance.py` | 130 | 供应链治理接口 |
| `agent_platform/api/value_management.py` | 246 | 价值管理接口；`value_management_postgres.py` 是存储层，不构成挂载 |

### 2.3 冻结判定（已拍板：全部冻结，不删）

| 处置 | 模块 | 理由 |
|---|---|---|
| **优先接线候选**（后续批次评估，不在本轮） | `idempotency`、`search`、`notifications` | 幂等是财务/派活的硬要求；搜索与通知是“一本账 + 我的事”的配套能力 |
| **长期冻结** | `digital_employees`、`evaluation_variants`、`marketplace`、`supply_chain`、`supply_chain_governance`、`value_management`、`graph_extraction`、`public_contract` | 无产品主线、无调用方；冻结登记并保留测试，禁止再新增同类沉淀 |
| **长期冻结（疑似重复实现）** | `knowledge_assets`、`knowledge_catalog`、`knowledge_asset_governance`、`prompt_operations` | 与已挂载的 `knowledge_memory` / `prompts` 功能重叠；需接线前先确认不与现有实现冲突 |

统一口径：**以上 15 个模块全部登记冻结、全部不删**；“优先接线候选”只是说明后续若要启用从这三项开始，不代表本轮动手。

## 3. 前端：不可达模块（24 + 1）与空映射路由（4）

### 3.1 生产零引用的页面/组件（24）

| 类别 | 文件 | 行数 | 处置（已拍板：冻结不删） |
|---|---|---|---|
| 重复实现 | `frontend/src/features/agents/AgentRuntimeList.tsx` | 189 | 真正生效的是 `AgentRuntimePage.tsx:64` 的同名导出（`App.tsx:43` 引用）；此文件冻结保留，不删 |
| 重复实现 | `frontend/src/pages/OfficePage.tsx`、`frontend/src/pages/office/OfficePage.tsx` | 492 / 403 | `/workspace/office` 走 `components/OfficeWorkspace.tsx`；两份 OfficePage 冻结保留 |
| 旧解析器 | `frontend/src/routes.ts` | 168 | `resolveRoute` 零引用，与 React Router 默认页是两套逻辑；冻结保留，B2-01 只要求不再新增调用方 |
| 未接线页面 | `frontend/src/features/quickstart/QuickStartPage.tsx` | 478 | **默认首页所需，按 B2-01 G1 接线，不进冻结清单** |
| 未接线页面 | `frontend/src/features/board/StatusBoardPage.tsx` | 710 | 对应 `/workspace/status`；**路由先移除**，组件冻结保留 |
| 未接线页面 | `frontend/src/features/audit/AuditEventDetailPage.tsx` | 63 | 对应 `/admin/audit/:eventId`；**路由先移除**，组件冻结保留 |
| 未接线页面 | `frontend/src/features/alerts/AlertsPage.tsx` | 227 | 无对应路由 |
| 未接线页面 | `frontend/src/features/extensions/ExtensionPublishersPage.tsx` | 389 | 后端 `extension_publishers` 已挂载，前端未接 |
| 未接线页面 | `frontend/src/features/evaluation/EvaluationInsightsPage.tsx` | 936 | 评测已有页面，洞察页未接 |
| 未接线页面 | `frontend/src/features/batches/BatchExecutionPage.tsx` | 464 | 后端 `batch` 已挂载，前端未接 |
| 未接线页面 | `frontend/src/features/replay/RunReplayPage.tsx` | 297 | 后端 `replay` 已挂载，前端未接 |
| 未接线页面 | `frontend/src/features/rag/RagPlaygroundPage.tsx` | 577 | 后端 `rag_playground` 已挂载，前端未接 |
| 未接线页面 | `frontend/src/features/prompts/PromptLifecyclePage.tsx` | 816 | 后端 `prompts` 已挂载，前端未接 |
| 未接线页面 | `frontend/src/features/knowledge/KnowledgeGraphPage.tsx` | 554 | 后端 `graph` 已挂载，前端未接 |
| 未接线页面 | `frontend/src/features/files/FilesWorkspace.tsx` | 266 | `/operations/files` 走 `SessionFileWorkbench`，此页未接 |
| 未接线页面 | `frontend/src/features/home/HomeWorkspace.tsx` | 629 | 仅被自身测试引用 |
| 未接线页面 | `frontend/src/features/business/BusinessManagementHub.tsx` | 161 | 无对应路由 |
| 未接线组件 | `frontend/src/components/GlobalSearchDialog.tsx` | 132 | 搜索弹窗未接（`GlobalSearch.tsx` 生效） |
| 未接线组件 | `frontend/src/components/GenericListPage.tsx` | 150 | 通用列表页未接（实际用 `CrudListPage`） |
| 未接线组件 | `frontend/src/components/NotificationPopover.tsx` | 97 | 通知弹层未接 |
| 未接线组件 | `frontend/src/components/crud/registry-configs.ts` | 141 | 注册表 CRUD 配置未接 |
| 未接线组件 | `frontend/src/auth/Can.tsx` | 24 | 权限包裹组件零引用，鉴权实际走 `RouteGuard` |
| 仅测试引用 | `frontend/src/components/office-desk-layout.ts` | 46 | 仅 `office-desk-layout.test.ts` 引用 |

不计入冻结：`frontend/src/vite-env.d.ts`（类型声明，非可执行模块）、`frontend/src/main.tsx`（入口）。

### 3.2 注册了路由但没有组件映射（4）

`App.tsx:484-559` 的 `if` 链未命中时统一落到 `EmptyState`“业务页面待模块接入”（`App.tsx:559`）。62 条注册路由中有 4 条落在该分支：

| path | 已有可复用组件 | 已拍板处置（2026-12-16） |
|---|---|---|
| `/workspace/quickstart` | `features/quickstart/QuickStartPage.tsx` | **接线，不移除**：它是 B2-01 已签字的默认落地页，属缺陷修复（B2-01 G1），不按死路由处理 |
| `/workspace/status` | `features/board/StatusBoardPage.tsx` | **先移除路由与导航**（含 `route-config.ts`、`page-map.md`、`route-contract.md`、面包屑/搜索建议）；`StatusBoardPage.tsx` 冻结保留 |
| `/admin/audit/:eventId` | `features/audit/AuditEventDetailPage.tsx` | **先移除路由与导航**；`AuditEventDetailPage.tsx` 冻结保留；审计列表页不受影响 |
| `/operations/blackboard/:entryId` | 无独立组件（黑板书视图在 `AgentCollaborationCenter` 内） | **先移除路由与导航**；黑板能力仍从协作中心进入，不新增组件 |

移除口径（三条统一）：

1. 只动“路由注册 + 导航条目 + 相关文档索引”，**不删组件文件**，组件进入第 4 节冻结清单。
2. 移除后直接访问该 path 必须返回 404，不得回落到首页；`route-contract.md` / `page-map.md` 同步删除条目并记录本次移除。
3. 后续若要恢复，先接线组件再重新注册路由，不允许“先注册空壳再补页面”。

## 4. CI 检查设计：模块必须被 import 或有 frozen 标记

### 4.1 规则

```text
对仓库内每个「可执行实现模块」M：
  reachable(M)  := M 可从入口集合经静态 import 图抵达
  frozen(M)     := M 登记在 scripts/module_reachability.frozen.txt
  必须满足：reachable(M) OR frozen(M)，否则 CI 失败
```

- 入口集合：后端 `agent_platform/api/app.py`、`agent_platform/production.py`、`agent_platform/worker.py`、`deploy/local_app.py`；前端 `frontend/src/main.tsx`。
- 排除集合（不参与判定）：`tests/`、`scripts/`、`**/__init__.py`、`agent_platform/storage/postgres/*.sql`、`*.d.ts`、迁移与构建产物 `agent_platform/web/static/`。
- “测试引用”不算可达：只被 `tests/` 导入的模块仍属未冻结即失败（对应第 2.1 节的 7 个模块）。
- 冻结条目一旦变为可达，CI 输出“可解冻”提醒但**不失败**；清单里路径已不存在则**失败**（防止清单腐烂）。

### 4.2 冻结清单格式

`scripts/module_reachability.frozen.txt`，UTF-8、TSV 四列，`#` 开头为注释：

```text
# path<TAB>reason<TAB>owner<TAB>review_by
agent_platform/api/supply_chain.py	未挂载且无产品主线，长期冻结不删	架构师	2026-03-31
frontend/src/features/home/HomeWorkspace.tsx	旧首页实现，已被 OperationsDashboard 取代	前端	2026-03-31
```

- `review_by` 到期后 CI 输出提醒（不失败），避免“永久冻结”。
- 新增冻结必须同时给 reason 与 owner，禁止空字段。

### 4.3 脚本与工作流

| 项 | 设计 |
|---|---|
| 脚本 | `scripts/check_module_reachability.py`，**只依赖标准库**（`ast` + `pathlib` + 正则解析 TS import），退出码 0/1，支持 `--json` 输出、`--update-frozen` 仅用于人工确认后重写清单（不自动加） |
| 判定实现 | 后端用 `ast.parse` 提取 `Import/ImportFrom`，解析为模块名后建图；前端用正则解析 `import ... from '<spec>'`、`export ... from`，按相对路径与 `@/` 别名归一 |
| 输出 | 人类摘要（未冻结未挂载 N 条 + 可解冻 M 条 + 过期 K 条）+ 机器 JSON（供 PR 注释） |
| Workflow | `.github/workflows/ci.yml` 新增 job `module-reachability`：`needs: changes`、`if: needs.changes.outputs.platform == 'true'`、Python 3.12、无第三方依赖，执行 `python scripts/check_module_reachability.py`；docs-only PR 不触发 |
| 与既有门禁关系 | 与 `scripts/check_test_inventory.py`、`scripts/validate_migrations.py` 同级；不替代 ruff / pytest，也不允许用 ignore 绕过 |

### 4.4 失败信息样例（要求可执行）

```text
module-reachability: 2 module(s) neither imported nor frozen
  agent_platform/api/marketplace.py       (147 lines, 0 production import)
  frontend/src/features/alerts/AlertsPage.tsx (227 lines, 0 production import)
Add to scripts/module_reachability.frozen.txt with reason+owner (冻结不删), or wire it into an entry point.
```

## 5. 执行顺序（本轮不做的事，写清顺序）

1. **本轮**：只落本文档与索引；不改任何源码、不删任何文件、不移除任何路由。
2. **下一步（死路由移除）**：移除 `/workspace/status`、`/admin/audit/:eventId`、`/operations/blackboard/:entryId` 的路由注册与导航条目，同步 `route-contract.md` / `page-map.md`；`/workspace/quickstart` 按 B2-01 G1 接线，不移除。
3. **再下一步（冻结登记）**：实现 `check_module_reachability.py` + 生成第一次冻结清单（把 2.1 / 2.3 全部登记），CI job 上线。
4. **长期**：冻结清单只增不删的“删除动作”一律不做；需要重新启用某项能力时，先接线再解冻对应条目。

顺序说明：先移除死路由（对外可见的空壳先消失），再登记冻结（对内不可达的模块留痕），避免“路由还在但页面是空的”长期挂着。

## 6. 验收标准

1. 冻结清单文件存在且每行四列齐全；未挂载模块 100% 登记（15 后端 + 24 前端），且清单**不用于删除授权**。
2. CI job 在“新增一个未被 import 且未登记的模块”的 PR 上必须失败，在登记后必须通过。
3. CI job 在 docs-only PR 上不运行（沿用 `changes` 的路径判定）。
4. 清单中已不存在的路径必须使 CI 失败（清单腐烂拦截）；已移除路由若仍残留在清单中同样失败。
5. “仅测试引用”的模块不得因测试存在而被判为可达（第 2.1 节 7 个模块必须出现在失败/冻结名单里）。
6. 三条死路由移除后：直接访问返回 404、导航无入口、`route-contract.md` / `page-map.md` 无残留；对应组件文件仍存在并已登记冻结。
7. 脚本只用标准库，可在无 `node_modules`、无 PostgreSQL 的环境执行。

## 7. 签字

**结论：已拍板通过。** 条件：

1. 冻结清单先行：CI 上线前必须完成一次全量登记，不允许“先红后补”。
2. 判定口径用 AST/TS 解析，不用正则最终裁定（正则仅作人工复核辅助）。
3. 只被测试引用的模块视为未挂载，不得用“有测试”当开放证据。
4. **冻结不删**：本次清单是留痕与门槛，不是删除许可证；任何删除必须另开评审。
5. 死路由按第 3.2 节先移除路由与导航、保留模块；`/workspace/quickstart` 例外，按 B2-01 接线。

架构签字：架构师（2026-12-16）

## 8. 已拍板与剩余默认

已拍板（2026-12-16，不再讨论）：

1. **冻结不删**：15 个后端模块与 24 个前端模块全部登记冻结，不做批量删除。
2. **死路由先移除**：`/workspace/status`、`/admin/audit/:eventId`、`/operations/blackboard/:entryId` 移除路由与导航；模块保留。
3. `/workspace/quickstart` 不属于死路由，按 B2-01 接线。

以下按既有默认执行，本批次不新增决策：

| 项 | 当前默认 |
|---|---|
| `review_by` 到期 | CI 只提醒，不失败；到期项由架构师集中复盘 |
| 冻结清单变更 | 只允许“新增条目”与“因路由移除而调整”；删除条目需评审 |
| 已移除路由的组件 | 保留在仓库并登记冻结，不删文件 |
