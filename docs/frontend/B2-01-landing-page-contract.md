# B2-01 落地页与主导航契约

> 状态：C6 契约草案（只写需求与契约，不写实现）
> 日期：2026-12-15
> 范围：默认落地页、主导航四项、存量路由保留可达但隐藏、403 常可达。
> 关联：[page-map.md](../frontend/page-map.md)、[route-contract.md](../frontend/route-contract.md)、[router-navigation.md](../frontend/router-navigation.md)、[B2-05 财务账本契约](B2-05-finance-ledger-contract.md)

## 0. 结论

- `/` 与 `/app` 默认落地到 `/workspace/quickstart`；`/workspace/overview` 保留可达但从主导航隐藏。
- 主导航只保留四项：**我的事 / 日程 / 账 / 成本**。
- 其余 17 条已注册、可实测的业务路由全部保留 path、保留可达，仅从导航隐藏；不删除、不改名。
- `/403` 必须始终可达（不受 auth 模式与导航影响），当前代码只写了分支、没有注册路由，属于缺口，必须在 B2-01 实现时补注册。
- 日程与账必须指定承载方，见第 3 节。

## 1. 当前事实（证据）

| 事实 | 位置 |
|---|---|
| 根路径当前重定向到 `/workspace/overview` | `frontend/src/App.tsx:143-150` |
| `/app` 也重定向到 `/workspace/overview` | `frontend/src/App.tsx:147-150` |
| 现有主导航为 7 个一级入口（工作台/3D 办公室/任务中心/Agent 协作/Workflow/成本分摊/系统管理） | `frontend/src/routes/route-config.ts:591-690` |
| `/workspace/quickstart` 已注册，标题“指令中心” | `frontend/src/routes/route-config.ts:31-37` |
| 页面路由 37 条、详情路由 17 条、全局路由 6 条、认证路由 2 条 | `frontend/src/routes/route-config.ts:20-800` |
| `/403` 只在渲染分支中判断，未在路由表中注册 | `frontend/src/App.tsx:156`；`route-config.ts` 无 `/403` |
| 旧 `routes.ts` 仍把 `/` 解析为第一条路由（工作台） | `frontend/src/routes.ts:21-27` |
| 前端四道门禁当前均为红 | 见 [C2 结论](../quality/C2-ruff-gate-conclusion.md) 第 4 节 |

## 2. 默认落地页契约

| 场景 | 契约 |
|---|---|
| 访问 `/` | 302/前端重定向到 `/workspace/quickstart` |
| 访问 `/app` | 重定向到 `/workspace/quickstart` |
| 已登录/未登录 | 默认落点一致；登录态判断由 auth 模式与路由守卫负责，不改变默认页 |
| 直接访问 `/workspace/overview` | 仍可访问，但不再作为默认页，不出现在主导航 |
| 刷新/分享 `/workspace/quickstart` | 深链可恢复，不依赖内存状态 |
| 未知路径 | 仍然 404，不得回落到 quickstart 冒充成功 |

`frontend/src/routes.ts:23` 的 `resolveRoute('/') → routes[0]` 与 React Router 的默认重定向是两套逻辑，B2-01 实现时必须统一，避免 `/` 在两处得到不同结果。

## 3. 主导航契约

### 3.1 一级导航（仅四项）

| 导航项 | 承载 path | 承载方 | 说明 |
|---|---|---|---|
| 我的事 | `/workspace/tasks` | #745 | 任务列表即“我的事”；不新建页面 |
| 日程 | `/workspace/tasks?view=schedule` | #745（排期能力由 D-05 定义） | 复用任务中心路由，`view=schedule` 表示日程视图；不新增空白路由 |
| 账 | `/workspace/finance-ledger` | **B2-05 财务域** | 新页面由 B2-05 交付；交付前以 capability `finance_ledger` 控制，未声明时入口不显示，避免死链 |
| 成本 | `/workspace/quality-cost` | #747 | 现有成本与质量中心 |

要求：

- 一级导航数量必须精确为 4，顺序为 我的事 → 日程 → 账 → 成本。
- 一级导航不显示子菜单；原 7 个分组下的入口全部转为隐藏路由（第 4 节）。
- 顶栏全局搜索、通知、用户菜单不属于“主导航”，不受本约束。
- auth 模式下仍只显示这四项；组织/RBAC 等管理入口从导航隐藏，但保留可达。

### 3.2 “账”的承载方说明

现有代码没有财务页面，只有工具与表：`ledger_create`、`ledger_add_entry`（`agent_platform/tools/registry_tools.py:1163-1180`）与 `platform_finance_ledger`/`platform_finance_entries`（无迁移，见 [B2-05](B2-05-finance-ledger-contract.md)）。因此：

- B2-01 只登记“账”入口与契约，不实现页面。
- 页面 path 定为 `/workspace/finance-ledger`，主责 B2-05。
- B2-05 未交付前，`getNavigationSections` 在缺少 `finance_ledger` capability 时不渲染该入口；不得指向 404 或占位假数据。
- 交付后补齐 route-config 注册与 route-contract/page-map 同步。

### 3.3 “日程”的承载方说明

- 不把系统定时任务页 `/admin/scheduler/jobs` 当作个人日程；它是平台运维作业（`route-config.ts:540-550`，主责 #751）。
- 个人日程承载在任务中心 `/workspace/tasks` 的 `view=schedule` 视图，主责 #745；字段与接口由 D-05 定义（计划开始/截止时间），B2-01 不实现排期逻辑。
- 在 D-05 未交付前，`view=schedule` 可显示“日程能力未上线”空态，但入口 path 必须可达，不得 404。

## 4. 存量路由：保留可达、导航隐藏

### 4.1 17 条实测业务路由（逐条）

以下 17 条来自当前 `route-config.ts` 的 `pageRoutes` 中 `/operations/*` 集合，排除 `/operations/tasks/timeline`（它属于“我的事”的子视图）。本轮逐条核对为已注册；浏览器级实测受前端 build 红阻塞，待四道门禁恢复后补跑。

| # | path | 主责 | 导航 |
|---|---|---|---|
| 1 | `/operations/dashboard` | #797 | 隐藏 |
| 2 | `/operations/agents` | #808 | 隐藏 |
| 3 | `/operations/agents/:agentId` | #808 | 隐藏 |
| 4 | `/operations/tasks/:taskId` | #745 | 隐藏 |
| 5 | `/operations/runs/:runId` | #745 | 隐藏 |
| 6 | `/operations/workflow-runs/:runId` | #746 | 隐藏 |
| 7 | `/operations/approvals` | #750 | 隐藏 |
| 8 | `/operations/approvals/:approvalId` | #750 | 隐藏 |
| 9 | `/operations/knowledge-bases` | #760 | 隐藏 |
| 10 | `/operations/documents/:documentId` | #760 | 隐藏 |
| 11 | `/operations/memories` | #750 | 隐藏 |
| 12 | `/operations/sessions` | #801 | 隐藏 |
| 13 | `/operations/conversations` | #762 | 隐藏 |
| 14 | `/operations/files` | #802 | 隐藏 |
| 15 | `/operations/blackboard/:entryId` | #746 | 隐藏 |
| 16 | `/operations/evaluation/datasets` | #803 | 隐藏 |
| 17 | `/operations/evaluation/runs` | #803 | 隐藏 |

### 4.2 其余已注册路由

同一规则适用于所有未列入四项主导航的已注册路由，包括但不限于：

- 工作空间：`/workspace/overview`、`/workspace/status`、`/workspace/collaboration`、`/workspace/office`、`/operations/tasks/timeline`
- 平台管理：`/admin/agents`、`/admin/workflows`、`/admin/models/providers`、`/admin/models/templates`、`/admin/models/routing`、`/admin/tools`、`/admin/skills`、`/admin/organization`、`/admin/access-control`、`/admin/rbac`、`/admin/settings`、`/admin/prompts`
- 全局：`/search`、`/notifications`、`/admin/audit`、`/admin/ops`、`/admin/scheduler/jobs`、`/admin/scheduler/subscriptions`
- 详情路由 17 条（`route-config.ts:342-516`）
- 认证：`/auth/login`、`/auth/initialize`（按 auth 模式可达）

契约：

1. **不删除、不改名、不改变语义**。隐藏只是从导航数据中移除。
2. 直接输入 path、刷新、从旧链接进入必须仍可解析并渲染对应页面。
3. 路由守卫、权限、API 授权不变；隐藏不构成安全边界。
4. 未知 path 仍 404，不得因为隐藏而回落到首页。
5. 面包屑不依赖导航可见性；隐藏路由仍能生成正确面包屑。

## 5. `/403` 常可达契约

- `/403` 必须注册为正式路由（建议放入 `globalRoutes`，`pageId: 'GLOBAL-FORBIDDEN'`，主责 #809），并由 `ForbiddenState` 渲染。
- 不设导航入口；不出现在主导航、子导航、搜索建议中。
- 不受 `auth.enabled` 影响：两种模式下直接访问都返回标准 403 页面，不得重定向到登录页或首页。
- 不被 `RouteGuard` 拦截成 404；渲染分支保留 `App.tsx:156` 的判断，但前提是路由表存在 `/403`。
- 服务端 API 的 403 语义不变；前端 403 页面只是展示层。
- 验收：`matchRoutes([...], '/403')` 命中；直接访问返回 403 内容；导航数据中不存在 `/403`。

## 6. 导航数据结构契约

```ts
type PrimaryNavItem = {
  id: 'my-work' | 'schedule' | 'ledger' | 'cost'
  label: '我的事' | '日程' | '账' | '成本'
  path: string
  capability?: 'finance_ledger'
}

getPrimaryNavigation(authEnabled, capabilities): PrimaryNavItem[] // 恰好 4 项（账未交付时可为 3 项，但契约条目仍为 4）
```

要求：

- 不再用 `navigationSections` 的 7 个分组渲染主导航；可保留该结构用于隐藏路由的元数据，但 `getVisibleNavigation` 不得把它返回给主导航。
- 四项的 `path` 必须存在于 `allCanonicalRoutes`；`账` 在 B2-05 交付前允许不存在，但必须有 capability 门控，不能产生死链。
- 导航顺序与 label 固定，不随 auth/capability 改变（只控制显隐）。
- 不把“账”与“成本”合并；两者数据源不同（财务流水 vs 模型用量账本）。

## 7. 验收标准

1. 访问 `/`、`/app` 都落到 `/workspace/quickstart`。
2. 主导航渲染恰好 4 项（账未交付时为 3 项 + 契约保留项），顺序正确。
3. 第 4.1 节 17 条 path 全部能直接访问并渲染，刷新不 404。
4. 第 4.2 节所有已注册路由仍可解析，数量不少于改造前。
5. `/403` 在 auth 开/关两种模式下都可达且渲染 403；导航中无入口。
6. 路由唯一性、详情主责唯一、深链参数解析等现有测试继续通过。
7. `page-map.md`、`route-contract.md`、`router-navigation.md` 同步更新，明确“默认首页 = quickstart”“主导航四项”“隐藏路由保留可达”。

## 8. 需用户拍板的点

- “日程”是否接受先复用 `/workspace/tasks?view=schedule`，还是必须独立页面。
- “账”的路径 `/workspace/finance-ledger` 是否确认；是否允许 B2-05 交付前入口不显示。
- 管理入口（组织/RBAC/系统设置）完全从主导航隐藏后，用户是否接受通过直接 URL 或全局搜索进入。
