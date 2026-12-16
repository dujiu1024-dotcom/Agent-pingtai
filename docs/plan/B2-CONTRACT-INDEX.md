# B2 契约与冻结清单索引

> 状态：**现行索引（2026-12-16）**；本文件是 B2 系列的唯一入口
> 基线：`14be4ccf77e2f29237e936eb09a78ae039594211`
> 说明：本批次只交付契约与审核结论，**不含实现代码**；所有条目均为“已拍板”，实现批次待排期。

## 一、交付清单

| 编号 | 文档 | 状态 | 结论 | 是否本批次新增 |
|---|---|---|---|---|
| B2-01 | [落地页与主导航契约（签字版 v1.1）](../frontend/B2-01-landing-page-contract.md) | **已拍板** | `/` 与 `/app` 落 `/workspace/quickstart`；主导航四项；62 条存量路由保留可达；`/403` 补注册；日程复用 `tasks?view=schedule`，管理入口仅 URL/搜索 | 在原草案上重写为签字版 |
| B2-02 | [规则路由与默认 Agent 技术边界（签字版 v1.1）](../architecture/B2-02-routing-boundary.md) | **已拍板** | 四级确定性路由：显式 → 规则表 → 租户默认 → 平台兜底；未命中回退并标注，不返回 422 | 新增 |
| B2-03 | [排期 Schema 审核与定稿（签字版 v1.1）](../architecture/B2-03-schedule-schema-review.md) | **已拍板（含表定位勘误）** | 排期列**只加 `platform_runs`**（生产任务路径），`platform_tasks` 不动；不复用 `available_at`；115 重写为 `115_run_schedule.sql`；前端今天/逾期读 run 两字段 | 在原草案上重写为签字版 |
| B2-05 | [财务两表契约（签字版 v1.2）](../architecture/B2-05-finance-ledger-contract.md) | **已拍板** | 物理基线为既有 `111_finance_ledger.sql`，缺口进 114；**凭证可空可后补**，**支出必须审批**（复用 `platform_approvals`） | 在原草案上重写为签字版 |
| B2-06 | [未挂载模块冻结清单与 CI 检查（签字版 v1.1）](../architecture/B2-06-frozen-inventory-signoff.md) | **已拍板** | 15 后端 / 24 前端模块**冻结不删**；3 条死路由先移除路由与导航、模块保留；CI 规则“被 import 或有 frozen 标记” | 新增 |

## 二、路径调整说明

按任务要求“路径可调整”，本批次落了三条约定：

1. B2-01 保留在 `docs/frontend/`（前端契约的既有归属），文件名不变。
2. B2-05 保留在 `docs/architecture/`（后端表与接口契约的既有归属），文件名不变。
3. B2-02 / B2-03 / B2-06 统一落在 `docs/architecture/`；本索引放在 `docs/plan/`，与 `INTEGRATION-REPORT.md` 同级，作为 B2 系列的入口。

引用规则：后续文档引用 B2 契约一律指向本索引，不再直接引用“草案”措辞。

## 三、相互依赖

```text
B2-01（落地页/导航）
  ├─ 依赖 B2-05：/workspace/finance-ledger 页面 + capability finance_ledger
  └─ 依赖 B2-03：scheduled_at / due_at + GET /workbench/schedule

B2-02（规则路由）
  └─ 独立；但与 B2-05 共用“幂等”语义（api/idempotency.py 当前未挂载，见 B2-06）

B2-06（冻结清单）
  └─ 与 B2-01 交界：quickstart 页面按 B2-01 接线；status / audit 详情 / blackboard 详情的路由先移除，组件冻结
```

## 四、实施顺序（建议）

1. B2-06 第一步：移除 3 条死路由的路由与导航（模块保留），再实现 `scripts/check_module_reachability.py` 并完成全量冻结登记（只登记，不删除）。
2. B2-05：落地 114 迁移（补 `opening_balance` / `idempotency_key` / `reverses_entry_id` / `approval_id` / `proof_file_id DROP NOT NULL` / 约束），再上 HTTP 接口与支出审批链路。
3. B2-03：落地 `115_run_schedule.sql`（`platform_runs` 加两列）+ run 领取条件变更 + 重试继承，带并发领取测试。
4. B2-02：把飞书 listener 的规则搬迁到平台，补租户默认与平台兜底表，删掉双实现。
5. B2-01：最后接线页面（quickstart 真实组件、四项导航、`/403`、`finance_ledger` 门控）。

理由：B2-01 是“展示层收口”，前置 schema 与能力键不到位时接线只能造假数据，与各契约的“不伪造”原则冲突。

## 五、本批次未做的事（避免误读）

- 未新增任何迁移 SQL、未改任何 Python / TypeScript 源码、未删除任何文件、未移除任何路由。
- 未执行前端 `pnpm` 门禁与后端 `pytest`（沙箱无平台依赖与 Node 环境）；文档中的代码事实均为静态读取结果。
- 未跑浏览器级验证；B2-01 的页面可达性验收留待实现批次。

## 六、变更记录

| 日期 | 变更 |
|---|---|
| 2026-12-16（第三次） | B2-03 勘误：排期列从 `platform_tasks` 改为 `platform_runs`（生产 workbench 实际路径），115 重写为 `115_run_schedule.sql`，补「今天/逾期」查询口径与 `available_at`/`scheduled_at` 职责边界 |
| 2026-12-16（第二次） | 按已定口径更新：B2-03 确认新增两列；B2-05 v1.2 凭证可空可后补 + 支出必须审批；B2-01 日程/管理入口拍板；B2-02 改四级路由（租户默认 + 平台兜底，不回 422）；B2-06 改为冻结不删 + 死路由先移除 |
| 2026-12-16 | 建立索引；B2-01 / B2-05 升级为签字版；新增 B2-02 / B2-03 / B2-06 |
| 2026-12-15 | （历史）B2-01 与 B2-05 为 C6 契约草案 |
