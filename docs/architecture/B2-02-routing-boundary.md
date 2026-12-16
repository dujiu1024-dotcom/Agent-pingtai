# B2-02 规则路由与默认 Agent 技术边界（签字版 v1.0）

> 状态：**架构签字版 v1.1（2026-12-16）**，只定技术边界与验收口径，不含实现代码
> 基线：`14be4ccf77e2f29237e936eb09a78ae039594211`
> 结论：**已拍板通过**——租户默认 Agent + 平台兜底，未命中回退并标注，不做语义路由
> 索引：[B2 契约与冻结清单索引](../plan/B2-CONTRACT-INDEX.md)
> 关联：[D-04 派活契约](D-04-D-05-D-07-contracts.md)、[B2-01 落地页契约](../frontend/B2-01-landing-page-contract.md)、[B2-03 排期审核](B2-03-schedule-schema-review.md)

## 0. 结论先行

“一句话把活安排下去”要求系统自己决定**派给谁**。基线里已经有一套能跑的规则路由，但它长在平台外的一个独立进程里，不可租户化、不可配置、不可审计、不可测试。B2-02 的边界是：把这套规则搬进平台、做成可治理的数据，**不**升级成模型语义路由。

| 判定 | 内容 |
|---|---|
| 做 | 显式指定 → 规则表（关键字/前缀/正则）→ 租户默认 Agent → 平台兜底，四级确定性匹配 |
| 做 | 决策结果回传 + 审计；规则与默认 Agent 的增删改都审计 |
| 不做 | LLM 语义路由、意图分类训练、按负载/成本挑 Agent、自动改派 |
| 不做 | 与模型路由（`agent_platform/models/runtime_router.py`）合并：一个选“谁干活”，一个选“用哪个模型” |
| 不碰 | 派活审批级别（D-04/B1-04 已定 L1 自动放行），本契约不改 |

## 1. 现状与缺口（证据）

| 事实 | 位置 | 缺口 |
|---|---|---|
| 路由逻辑只存在于飞书监听进程：`Router.resolve()` 返回 `(agent_id, 展示名, 原因)` | `agent_platform/feishu/listener.py:294-318` | 不是平台能力，console / QuickStart 用不到；同一句话在两处会得到不同结果 |
| 匹配算法：显式 `/agent` 或 `#agent` → 关键字命中 +3.0/词 → 描述 bigram 相似度 ×2.0 → 无命中走默认 | `feishu/listener.py:272-318`、`:210-217` | 权重硬编码，无优先级、无阈值、不可解释（只回“意图”） |
| 关键词表来自环境变量，且默认值里同一关键词被多个 Agent 共用（如“运维”“记账”同时出现在 ops 与 test-ops） | `feishu/listener.py:51-63` | 冲突时靠遍历顺序决定，结果不稳定；改规则要重启进程 |
| 默认 Agent 来自 `FEISHU_AGENT_ID` / `FEISHU_DEFAULT_AGENT` | `feishu/listener.py:47-49` | 全局单值，无租户维度；配置错了没有任何告警 |
| 任务提交接口强制 `agent_id`，没有“自动路由”入口 | `agent_platform/api/workbench.py:136-141` | 平台侧根本没有路由入口，规则路由无法被其它调用方复用 |
| Agent 目录来自注册表 `/registry/agents`，含 `definition.name` / `definition.description` | `feishu/listener.py:247-270`；`QuickStartPage.tsx:97-102` | 规则只能吃描述文本，没有显式标签字段 |

## 2. 技术边界

### 2.1 路由四级（确定性，可解释；已拍板）

```text
1) 显式指定：请求带 agent_id（或文本 /agent <id>、#<id>）
2) 规则命中：租户规则表按 priority 升序求值，第一条命中即返回
3) 租户默认 Agent：本租户配置的默认 Agent
4) 平台兜底 Agent：平台级兜底（部署必配）
```

- 任一级命中即结束，不叠加、不打分、不做加权融合。
- 同级多条命中：`priority` 升序 → `rule_id` 字典序，保证同输入同输出。
- **未命中不回 422**：一律回退到租户默认 → 平台兜底，并在决策里标注 `reason='tenant_default'` 或 `reason='platform_fallback'`、`fallback_used=true`，前端/审计可见“已按默认 Agent 承接”。
- 只有一种情况会阻断：`4)` 也未配置（部署缺陷）。平台兜底是部署前置校验项，启动时校验失败即 fail fast，运行期不会出现“无路由可派”。
- 回退不是静默降级：必须写审计 `routing.resolve`（含 `fallback_used`），并累加可观测指标“未命中率”，用于后续补规则。

### 2.2 规则形态

| 类型 | 语义 | 限制 |
|---|---|---|
| `keyword` | 文本包含任一关键词（大小写归一，中文按字面） | 单条 ≤ 20 个词，单词 ≤ 32 字符 |
| `prefix` | 文本以指定前缀开头 | ≤ 64 字符 |
| `regex` | POSIX 正则部分匹配 | ≤ 200 字符；禁止回溯炸弹（保存时编译校验 + 长度限制）；不允许捕获组回填 |

- 一条规则只指向一个 `target_agent_id`，且必须是本租户 `platform_agents` 中存在的 Agent（保存时校验，运行时再校验一次）。
- 规则不携带提示词、不携带参数、不做改写：路由只回答“派给谁”。

### 2.3 数据归属

新增三张表（规则与租户默认租户隔离；平台兜底为平台级单行；随 B2-02 实现批次交付迁移，编号排在 115 之后）：

| 表 | 关键列 | 约束 |
|---|---|---|
| `platform_agent_routing_rules` | `tenant_id`、`rule_id`、`priority`、`match_type`、`pattern`、`target_agent_id`、`enabled`、`created_by`、`created_at`、`updated_at` | PK `(tenant_id, rule_id)`；FK `(tenant_id, target_agent_id) → platform_agents`；`priority` 唯一化建议 `(tenant_id, priority)` 避免歧义 |
| `platform_agent_routing_defaults` | `tenant_id` PK、`default_agent_id`、`updated_by`、`updated_at` | FK `(tenant_id, default_agent_id) → platform_agents`；一个租户一行 |
| `platform_agent_routing_platform_default` | `singleton_id smallint` PK `CHECK (singleton_id = 1)`、`default_agent_id`、`updated_by`、`updated_at` | 平台级兜底，全表最多一行；`default_agent_id` 非空（部署必配） |

- 规则与租户默认值不得跨租户读取；不存在“全局规则表”。
- 平台兜底只回答“规则与租户默认都没有时派给谁”，不参与优先级排序，不覆盖任何租户配置。
- 删除 Agent 前必须先处理引用它的规则、租户默认与平台兜底（FK `ON DELETE RESTRICT`），不允许悬空指向。
- 平台兜底 Agent 必须是已发布且 `status='active'`；启动校验：不存在 / 非 active → 拒绝启动并给出明确错误。

### 2.4 决策的输出与固化

路由决策必须随任务落库并可回放：

```json
{ "agent_id": "finance", "reason": "rule", "rule_id": "rule-expense",
  "matched_pattern": "报销", "fallback_used": false }
```

- 任务创建响应必须回传 `routing` 对象；`reason ∈ {explicit, rule, tenant_default, platform_fallback}`。
- `fallback_used = reason ∈ {tenant_default, platform_fallback}`；前端需可见提示（“未匹配到规则，已按默认 Agent 承接”）。
- 决策在任务创建时固化（写入任务 input 的同级字段或审计明细），**规则后续变更不回溯历史任务**。
- 幂等重放返回原任务与原决策，不重新路由。

### 2.5 权限与审计

- `routing.read` / `routing.write`：规则与默认 Agent 的读 / 写；是否复用 admin 权限由后端在实现时对齐现有权限模型，但**不得出现“任何登录用户都能改默认 Agent”**。
- 审计事件：`routing.rule.create` / `routing.rule.update` / `routing.rule.delete` / `routing.default.update` / `routing.resolve`（后者可按采样或按任务创建记录）。
- 审计写入失败必须阻止规则变更。
- 规则变更、默认 Agent 变更都必须记录 before/after。

### 2.6 与既有入口的关系

| 入口 | 变更 |
|---|---|
| `POST /workbench/tasks` | `agent_id` 变为可选；不传时走路由；传了就是 explicit，不查规则表 |
| 飞书 listener | 停止自带实现，改为调用平台路由（可保留本地 `_explicit` 解析，但结果必须以平台返回为准） |
| QuickStart 页面 | 可保留“手动选 Agent”，另加“交给平台安排”选项；不得在前端复制规则表 |
| 调度/定时作业 | 不参与路由；定时作业触发任务时必须显式给 `agent_id` |

## 3. 验收口径

1. **确定性**：同一输入连续 100 次路由结果一致；规则集合不变时无随机性。
2. **优先级**：两条规则同时命中时，`priority` 小者生效；`priority` 相同时按 `rule_id` 字典序，结果可预测。
3. **四级顺序**：显式指定压过规则；规则命中时不落到默认；租户默认存在时不落到平台兜底（用“租户默认 A、平台兜底 B、规则 C”三组用例验证）。
4. **回退不报错**：无规则命中、有租户默认 → 200/202 创建任务，`reason='tenant_default'`、`fallback_used=true`；无租户默认、有平台兜底 → `reason='platform_fallback'`、`fallback_used=true`；两种情况都**不返回 422**。兜底 Agent 存在但 `status != 'active'` → 409 `agent_not_available`。
5. **部署前置**：平台兜底未配置 → 启动失败并给出明确错误（不在运行期返回 422）。
6. **悬空引用**：规则指向不存在/停用 Agent → 保存 422；运行时 409 并留审计。
7. **租户隔离**：A 租户规则与默认 Agent 对 B 租户不可见、不可命中；跨租户 `rule_id` / `tenant_id` 读取 404；平台兜底只读，租户不可改。
8. **审计与可观测**：规则与默认值的增删改各留一条含 before/after 的审计；任务创建留 `routing.resolve`（含 `fallback_used`）；未命中率有指标可查。
9. **单一实现**：仓库中不得存在第二套规则匹配实现；飞书 listener 的 `_score` 加权算法在 B2-02 落地后删除（可用 grep 断言，纳入 B2-06 的 CI 检查思路）。
10. **可解释**：任一任务详情能回答“为什么派给它”：`reason` + `rule_id` + `matched_pattern` + `fallback_used`。
11. **性能边界**：路由求值不逐条查库（规则集按租户缓存，变更后失效）；规则数 1000 条时任务创建不因路由产生额外往返。

## 4. 明确不做（防止范围蔓延）

- 不用 LLM 做意图识别或参数抽取。
- 不做“按历史成功率/成本挑 Agent”。
- 不做自动改派（派活失败后由父 Agent 或用户决定）。
- 不做跨租户共享规则市场。
- 不把模型路由规则（`/admin/models/routing`）与 Agent 路由规则合并成一张表：前者选模型模板，后者选执行体。

## 5. 影响面与风险

| 影响面 | 说明 | 风险 |
|---|---|---|
| `api/workbench.py` | `agent_id` 可选、响应加 `routing` | 现有调用方假设 `agent_id` 必填；需保持“传了就按传的走”的兼容 |
| `feishu/listener.py` | 删除本地加权匹配，改调平台 | listener 是独立进程，需处理平台不可用时的降级（降级为显式默认 Agent，并记录告警） |
| 新增三张表 | 迁移 + 权限 + 审计 | 与 B2-03 / B2-05 的迁移编号需统一排期，避免重复编号 |
| 前端 | QuickStart 增加“自动路由” | 不得在前端复制规则，只展示决策结果 |

## 6. 签字

**结论：已拍板通过（边界收窄版）。** 生效条件：

1. 只实现 2.1 的四级确定性路由；任何语义/打分路由需要重新评审。
2. 规则与租户默认 Agent 一律租户级，禁止全局规则；平台兜底只做兜底，不参与优先级排序。
3. 未命中**回退到租户默认 → 平台兜底**，并在决策与审计里标注 `fallback_used=true`，不返回 422。
4. 决策必须可解释、可回放、可审计；历史任务不因规则变更而改写。
5. 飞书 listener 的双实现必须删干净，验收第 9 条为硬门槛。

架构签字：架构师（2026-12-16）

## 7. 已拍板与剩余默认

已拍板（2026-12-16，不再讨论）：

1. **租户级默认 Agent + 平台级兜底**：租户可各配一个默认；平台兜底为部署必配，租户只能读。
2. **未命中回退默认并标注**，不返回 422；回退必须写审计与指标。

以下按既有默认执行，本批次不新增决策：

| 项 | 当前默认 |
|---|---|
| 规则冲突 | 严格按人工 `priority` 升序，再按 `rule_id` 字典序；不做“更长关键词优先”的隐式加权 |
| 规则变更审批 | 按 `routing.write` 直接生效，记录 before/after 审计；不引入二级审批 |
| 未命中兜底 | 就是租户默认 / 平台兜底，不转人工、不新建“通用助理”实体 |
