# B2-01 落地页与主导航契约（签字版 v1.0）

> 状态：**架构签字版 v1.1（2026-12-16）**，替代 2026-12-15 的 C6 契约草案与 v1.0
> 基线：`14be4ccf77e2f29237e936eb09a78ae039594211`
> 签字结论：**每条已拍板（条件见第 9 节）**
> 范围：默认落地页、主导航四项、存量路由保留可达、`/403` 常可达；只定契约，不含实现。
> 索引：[B2 契约与冻结清单索引](../plan/B2-CONTRACT-INDEX.md)
> 关联：[page-map.md](page-map.md)、[route-contract.md](route-contract.md)、[router-navigation.md](router-navigation.md)、[B2-05 财务账本契约](../architecture/B2-05-finance-ledger-contract.md)、[B2-03 排期审核](../architecture/B2-03-schedule-schema-review.md)

## 0. 签字结论

草案的需求方向全部保留，但基线代码比草案写作时多出两处**必须写进验收的缺口**，因此签字为“有条件通过”，不是无条件通过。

| 编号 | 缺口 | 证据 | 处置 |
|---|---|---|---|
| G1 | `/workspace/quickstart` 只注册了路由，**没有任何组件渲染**，落到占位空态 | `frontend/src/App.tsx:484-559` 无 quickstart 分支；`pageRoutes` 注册见 `frontend/src/routes/route-config.ts:31-37`；组件存在但零引用：`frontend/src/features/quickstart/QuickStartPage.tsx` | 默认落地页验收必须包含“渲染真实指令中心”，否则等于把首页落到“业务页面待模块接入” |
| G2 | 前端 capability 快照里**没有** `finance_ledger` | `agent_platform/api/app.py:565-590` 的 features 列表无该键 | “账”入口的显隐门控在 B2-05 落地时必须由后端补该键，前端不得自造 |

草案已有的判断经复核全部成立：`/` 与 `/app` 都重定向到 `/workspace/overview`（`App.tsx:143-150`）；`/403` 只在渲染分支判断、未在路由表注册（`App.tsx:156`，`route-config.ts` 全文无 `/403`）；路由表规模 37 / 17 / 6 / 2（`route-config.ts:20-342 / 344-517 / 519-568 / 789-808`）；旧 `frontend/src/routes.ts` 已无任何 import，属死代码（`routes.ts:152` 的 `resolveRoute` 只被自身引用）。

## 1. 默认落地页契约

| 场景 | 契约 |
|---|---|
| 访问 `/` | 重定向到 `/workspace/quickstart` |
| 访问 `/app` | 重定向到 `/workspace/quickstart` |
| 已登录 / 未登录 | 默认落点一致；登录态只影响守卫，不改变默认页 |
| 直接访问 `/workspace/quickstart` | 渲染真实指令中心（G1），不得渲染占位空态 |
| 直接访问 `/workspace/overview` | 仍可达，但不再是默认页、不进主导航 |
| 刷新 / 分享 quickstart | 深链可恢复，不依赖内存状态 |
| 未知路径 | 仍然 404，不得回落到 quickstart 冒充成功 |

- 两套解析必须统一：`App.tsx` 的重定向与 `routes.ts:152` 的 `resolveRoute('/')→routes[0]` 不得给出不同结果；推荐直接删除死代码 `routes.ts`（B2-06 冻结清单第 1 项），而不是维持两套。
- quickstart 依赖的接口必须已挂载：`/api/platform/v1/workbench/capabilities`、`/api/platform/v1/registry/agents`、`/api/platform/v1/workbench/tasks`（`QuickStartPage.tsx:88-108`）。`registry` 或 `task_execution` 能力缺失时页面显示“能力未开启”，但仍可达。

## 2. 主导航契约

### 2.1 一级导航（精确四项）

| 导航项 | 承载 path | 承载方 | 说明 |
|---|---|---|---|
| 我的事 | `/workspace/tasks` | #745 | 任务列表即“我的事”，不新建页面 |
| 日程 | `/workspace/tasks?view=schedule` | #745（字段见 B2-03） | 复用任务中心路由，`view=schedule` 为日程视图 |
| 账 | `/workspace/finance-ledger` | B2-05 | 新页面由 B2-05 交付；交付前以 capability `finance_ledger` 门控，未声明时不渲染入口 |
| 成本 | `/workspace/quality-cost` | #747 | 现有成本与质量中心，数据源是模型用量账本 |

要求：

1. 一级导航数量精确为 4，顺序固定：我的事 → 日程 → 账 → 成本。
2. 一级导航不显示子菜单；原 7 个分组（`route-config.ts:593-692`）不再作为主导航数据源。
3. 顶栏全局搜索、通知、用户菜单不属于主导航，不受本约束。
4. auth 模式下仍只显示这四项；组织 / RBAC 等管理入口从导航隐藏但保留可达。

### 2.2 “账”的门控

- path 定为 `/workspace/finance-ledger`，主责 B2-05；B2-01 只登记入口，不实现页面。
- 门控键必须在后端 features 快照中真实存在（当前缺失，见 G2）；缺键时入口不渲染，**不得指向 404、不得放占位假数据**。
- B2-05 交付后同步注册 route-config，并更新 `page-map.md`、`route-contract.md`。
- “账”与“成本”不合并：前者是公司真实资金流水，后者是模型用量估算（边界见 B2-05 第 7 节）。

### 2.3 “日程”的承载

- 个人日程承载在 `/workspace/tasks?view=schedule`（**已拍板**，见第 10 节），不把 `/admin/scheduler/jobs`（系统巡检作业，`route-config.ts:540-550`）当个人日程。
- 字段、默认规则与空值语义以 [B2-03](../architecture/B2-03-schedule-schema-review.md) 签字结论为准。
- B2-03 未落地前，`view=schedule` 只显示“日程能力未上线”空态，入口 path 必须可达。

## 3. 存量路由：保留可达、导航隐藏

### 3.1 17 条 `/operations/*` 业务路由

逐条来自 `route-config.ts` 的 `pageRoutes`，排除 `/operations/tasks/timeline`（“我的事”的子视图）：

| # | path | 主责 |
|---|---|---|
| 1 | `/operations/dashboard` | #797 |
| 2 | `/operations/agents` | #808 |
| 3 | `/operations/agents/:agentId` | #808 |
| 4 | `/operations/tasks/:taskId` | #745 |
| 5 | `/operations/runs/:runId` | #745 |
| 6 | `/operations/workflow-runs/:runId` | #746 |
| 7 | `/operations/approvals` | #750 |
| 8 | `/operations/approvals/:approvalId` | #750 |
| 9 | `/operations/knowledge-bases` | #760 |
| 10 | `/operations/documents/:documentId` | #760 |
| 11 | `/operations/memories` | #750 |
| 12 | `/operations/sessions` | #801 |
| 13 | `/operations/conversations` | #762 |
| 14 | `/operations/files` | #802 |
| 15 | `/operations/blackboard/:entryId` | #746 |
| 16 | `/operations/evaluation/datasets` | #803 |
| 17 | `/operations/evaluation/runs` | #803 |

已注册不等于已实现：其中第 15 条 `/operations/blackboard/:entryId` 当前**没有独立组件**，会落到 `App.tsx:559` 的占位空态，处置方式见 [B2-06 第 3.2 节](../architecture/B2-06-frozen-inventory-signoff.md)。其余 16 条均有组件映射。

### 3.2 其余已注册路由

同一规则适用于全部未列入四项主导航的已注册路由（工作空间、平台管理、全局、详情、认证）。契约：

1. **不删除、不改名、不改变语义**；隐藏仅指从导航数据中移除。
2. 直接输入 path、刷新、旧链接进入必须仍可解析并渲染。
3. 路由守卫、权限、API 授权不变；隐藏不构成安全边界。
4. 未知 path 仍 404，不因隐藏而回落首页。
5. 面包屑不依赖导航可见性，隐藏路由仍能生成正确面包屑。

## 4. `/403` 常可达契约

- `/403` 必须注册进路由表（建议 `globalRoutes`，`pageId: 'GLOBAL-FORBIDDEN'`，主责 #809），由 `ForbiddenState` 渲染。
- 不设导航入口，不出现在主导航、子导航、搜索建议。
- 不受 `auth.enabled` 影响：两种模式下直接访问都返回 403 页面，不重定向登录页或首页。
- 不被 `RouteGuard` 拦成 404；保留 `App.tsx:156` 的渲染分支，前提是路由表确有 `/403`。
- 验收：`matchRoutes([...], '/403')` 命中；直接访问渲染 403；导航数据中不存在 `/403`。

## 5. 导航数据结构契约

```ts
type PrimaryNavItem = {
  id: 'my-work' | 'schedule' | 'ledger' | 'cost'
  label: '我的事' | '日程' | '账' | '成本'
  path: string
  capability?: 'finance_ledger'
}

getPrimaryNavigation(authEnabled, capabilities): PrimaryNavItem[] // 契约条目恒为 4
```

- `getVisibleNavigation` 不得把 7 分组结构返回给主导航；该结构可保留作隐藏路由元数据。
- 四项的 `path` 必须存在于注册路由表；“账”在 B2-05 交付前允许不存在，但必须有 capability 门控，不得产生死链。
- 顺序与 label 固定，auth / capability 只控制显隐，不改顺序。

## 6. 验收标准

1. `/`、`/app` 都落到 `/workspace/quickstart`，且渲染真实指令中心（G1 关闭）。
2. 主导航渲染恰好 4 项（“账”未交付时 3 项 + 保留契约条目），顺序正确。
3. 3.1 节 17 条 path 全部可直接访问；刷新不 404。其中 16 条必须渲染真实组件，`/operations/blackboard/:entryId` 按 B2-06 第 3.2 节处置（接线或移除路由），处置前允许占位但必须在 `route-contract.md` 标注。
4. 3.2 节所有已注册路由仍可解析，数量不少于 62 条（37+17+6+2），不得因改造净减。
5. `/403` 在 auth 开 / 关两种模式下可达并渲染 403，导航无入口。
6. 默认页不得落到 `EmptyState`“业务页面待模块接入”占位（`App.tsx:559-570`）。
7. `page-map.md`、`route-contract.md`、`router-navigation.md` 同步更新为“默认首页 = quickstart”“主导航四项”“隐藏路由保留可达”。

## 7. 影响面与风险

| 影响面 | 说明 | 风险 |
|---|---|---|
| `frontend/src/App.tsx` | 两处重定向、路由映射表补 quickstart 与 `/403` | 页面映射是 `if` 链，新增分支顺序错会遮蔽既有路由 |
| `frontend/src/routes/route-config.ts` | 导航数据源换为四项；`/403` 注册 | 现有 7 分组仍被 `route-config.test.ts:25` 等用例断言，需同步改断言而不是删用例 |
| `agent_platform/api/app.py` | 新增 capability `finance_ledger` | 与 B2-05 交付顺序耦合：先加键再放页面，否则入口恒隐藏 |
| `frontend/src/routes.ts` | 建议删除（零引用） | 若仍有测试引用需先迁移测试，见 B2-06 |

## 8. 与 B2-05 / B2-03 的接口

- B2-01 依赖 B2-05 产出：`/workspace/finance-ledger` 页面 + `finance_ledger` capability 键。
- B2-01 依赖 B2-03 产出：`scheduled_at` / `due_at` 字段与 `GET /workbench/schedule`，供 `view=schedule` 使用。
- 三者顺序：B2-03 / B2-05 的 schema 先定（本文档已签），页面接线在后；B2-01 不得先造假数据占位。

## 9. 签字与条件

**结论：有条件通过。** 条件：

1. G1 必须并入 B2-01 验收（quickstart 渲染真实组件），不得只改重定向就算完成。
2. G2 由 B2-05 交付 `finance_ledger` capability 键，“账”入口才可显示；在此之前入口不渲染。
3. 第 6 节第 7 条三份前端文档同步更新后，本契约才转“已交付”。

架构签字：架构师（2026-12-16）

## 10. 已拍板口径（2026-12-16）

1. **“日程”复用 `/workspace/tasks?view=schedule`**，不新建独立日程页面；字段与接口以 B2-03 签字版为准。
2. **“账”路径定为 `/workspace/finance-ledger`**；B2-05 交付前入口不显示（capability `finance_ledger` 门控），不允许死链或假数据。
3. **管理入口（组织 / RBAC / 系统设置等）完全从主导航隐藏**，仅通过直接 URL 或全局搜索进入；隐藏不构成安全边界，权限仍由路由守卫与 API 授权决定。

以上三条不再讨论；后续如需变更，走变更评审而不是在实现里自行放宽。
