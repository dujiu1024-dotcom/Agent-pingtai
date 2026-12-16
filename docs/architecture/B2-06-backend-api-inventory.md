# B2-06 后端 API 挂载盘点（待架构师定稿）

> 基线：`14be4ccf77e2f29237e936eb09a78ae039594211`
> 范围：`agent_platform/api/*.py`、`agent_platform/web/*.py` 中的 router 工厂，对照 `agent_platform/api/app.py` 与 `agent_platform/production.py` 的实际 `include_router` 调用。
> 原则：本盘点只做「挂载 / 冻结 / 补齐」判断，**不删除任何模块**，不改动 B1 审批与红线语义。

## 1. 盘点方法

1. 静态扫描 `agent_platform/api/` 与 `agent_platform/web/` 中返回 `APIRouter` 的 `create_*_router` 工厂。
2. 在 `agent_platform/api/app.py`、`agent_platform/production.py` 中收集实际调用的工厂函数名。
3. 差额即未挂载模块；再用 `grep` 确认是否被其它 router 间接组合。
4. 注意：`agent_platform/api/webhook_deliveries.py` 的工厂名为 `create_webhook_delivery_admin_router`，已由 `app.py` 挂载；简单前缀扫描会漏，已人工校正。

当前 `create_platform_app`/`production.py` 实际挂载 35 个 router 工厂（含 `web` 的 board/console 页面；另有 `create_platform_app` 组合入口本身不计）；未挂载的 API 模块共 13 个。

## 2. 未挂载 API 清单与建议

| 模块 | 主要路由前缀 | 能力 | 现状 | B2 闭环判断 | 建议 |
|---|---|---|---|---|---|
| `api/notifications.py` | `/api/platform/v1/notifications` | 由待审批、死信派生的只读通知流 | 仅单测 | **闭环必需**：「我的事」需要审批/异常提醒 | 补齐：配置 `connection_factory` + 身份后挂载；先只读 |
| `api/digital_employees.py` | `/digital-employees`、`/team-templates` | 数字员工目录与团队模板 | 仅单测 | 与已挂载 `registry` 的 Agent 管理重叠 | 冻结：不新增第二套 Agent 目录 |
| `api/evaluation_variants.py` | 多模型评测 variants | 多变体评测运行 | 仅单测 | 不属于当前「一单一账」主线 | 冻结 |
| `api/graph_extraction.py` | 知识图谱抽取作业 | 图谱抽取后台作业 | 无引用 | 不阻塞 B2 | 冻结 |
| `api/knowledge_asset_governance.py` | `/knowledge/assets` | 资产质量/新鲜度/ACL 传播治理 | 仅单测 | 知识治理后置 | 冻结 |
| `api/knowledge_assets.py` | `/knowledge/assets` | 资产登记与血缘事件 | 仅单测 | 与上者同前缀，先冻结避免冲突 | 冻结 |
| `api/knowledge_catalog.py` | `/knowledge` | 知识集合与索引目录 | 仅单测 | 已挂载 `knowledge_memory`/`knowledge_upload` 可覆盖基础闭环 | 冻结 |
| `api/marketplace.py` | `/marketplace` | 生态市场治理 | 无引用 | 不在当前产品线 | 冻结 |
| `api/prompt_operations.py` | `/prompts` | Prompt 测试、评测门禁发布、回滚 | 仅单测 | 已挂载 `prompts` 注册表；运营操作后置 | 冻结 |
| `api/search.py` | `/search` | 跨实体全局搜索 | 无引用 | 非「输入框 + 事卡片 + 账」最小闭环 | 冻结 |
| `api/supply_chain.py` | `/supply-chain` | 供应链准入 | 无引用 | 不在当前产品线 | 冻结 |
| `api/supply_chain_governance.py` | `/supply-chain` | 供应链生命周期与运行时观测 | 无引用 | 与上者同前缀，冻结避免路由竞争 | 冻结 |
| `api/value_management.py` | `/value-management` | 企业 AI 价值管理 | 无引用 | 与成本中心/财务账边界重叠 | 冻结；如启用必须先划清与 `finance.*` 的账本边界 |

## 3. 非 router 辅助模块（不属于未挂载 API）

`api/contract.py`、`api/idempotency.py`、`api/identity_context.py`、`api/public_contract.py`、`api/route_health.py` 是契约/中间件/工具模块，不通过 `include_router` 暴露，保持现状。

## 4. 已挂载但仅生产环境存在的路由

以下路由在 `production.py` 中挂载，`create_platform_app`（no-auth/测试组合）不会挂载：

- `api/scheduler.py`
- `api/office.py`
- `web/board_page.py`
- `web/console_pages.py`

这不属于缺失，但意味着任何绕过 `production.py` 的组合都不会暴露调度与看板页面；B2-06 只记录，不调整。

## 5. 需架构师定稿的点

1. `notifications` 是否作为 B2「我的事」的 P1 闭环能力先挂载（只读）。
2. `value_management` 与 B2-05 财务账的边界：冻结到何时、启用时是否需要单独的账本命名与权限键。
3. `knowledge_assets` 与 `knowledge_asset_governance` 同前缀并存，未来二选一或合并由架构师定，不在本批次处理。
4. 冻结模块保留代码与测试，仅在 `docs/architecture` 标注状态；**不删除模块**。
