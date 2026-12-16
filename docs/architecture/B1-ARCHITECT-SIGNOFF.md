# B1 整改架构师设计与签字索引

> 日期：2026-12-15
> 分支：`trae/agent-422b5460daffe809`（独立分支，未推 main）
> 范围：整改方案 B1 中架构师负责的设计与签字项（B1-04、B1-05、C2、C6）

## 交付清单

| 项 | 文档 | 状态 | 结论 |
|---|---|---|---|
| B1-04 审批闭环设计签字 | [B1-04-approval-closed-loop-signoff.md](B1-04-approval-closed-loop-signoff.md) | **设计通过** | L2 创建审批并暂停、批准后带审批重试、拒绝/过期失败；状态机、幂等、审计、前后端接口已定 |
| B1-05 红线守护设计 | [B1-05-redline-guard-design.md](B1-05-redline-guard-design.md) | **通过（已加严）** | 五个财务/身份工具定 L2；三层守护全必过（注册拦截/发现后静态断言/risk 取 max）；L3 语义不变 |
| C2 ruff 口径书面结论 | [../quality/C2-ruff-gate-conclusion.md](../quality/C2-ruff-gate-conclusion.md) | **结论已出，门禁未达标** | include 不漏“已改动文件”，但漏“未改动存量”；当前全量 467 条红；前端四道全红；给出 exclude 规则与收敛顺序 |
| C6 B2-01 落地页契约 | [../frontend/B2-01-landing-page-contract.md](../frontend/B2-01-landing-page-contract.md) | **已拍板 v1.1** | `/`→quickstart；主导航四项；62 条存量路由保留可达；`/403` 补注册；日程复用 `tasks?view=schedule`；管理入口仅 URL/搜索 |
| C6 B2-05 财务两表契约 | [B2-05-finance-ledger-contract.md](B2-05-finance-ledger-contract.md) | **已拍板 v1.2** | 物理基线为既有 `111_finance_ledger.sql`；缺口进 114；凭证可空可后补；支出必须审批（复用 `platform_approvals`）；余额唯一写入方为触发器 |
| C6 D-04/D-05/D-07 | [D-04-D-05-D-07-contracts.md](D-04-D-05-D-07-contracts.md) | **技术侧定稿草案** | 派活/排期/财务范围定稿；未拍板项已列出；D-05 的 `available_at` 复用结论已被 [B2-03](B2-03-schedule-schema-review.md) 推翻，排期列定在 `platform_runs` |

> B2 系列（B2-01/02/03/05/06）的签字版入口见 [B2 契约与冻结清单索引](../plan/B2-CONTRACT-INDEX.md)。

## 关键实测证据

### 后端

```text
$ python3 -m ruff check
Found 117 errors.

$ git ls-files '*.py' | xargs python3 -m ruff check --statistics
Found 467 errors.
```

- 无参数只检查 `pyproject.toml:14-204` 的 include 白名单；显式传入全部 tracked 文件得到 467 条，证明 changed-files 步骤不会漏“被改动文件”，但未改动存量永远不被检查。
- 分布：`tests/` 444、`agent_platform/` 14、`deploy/` 8、`tools/` 1。

### 前端（Node 22.23.4 / pnpm 9.15.9；`.nvmrc` 要求 20.19.0）

| 门禁 | 结果 |
|---|---|
| `pnpm lint` | 失败，20 errors |
| `pnpm typecheck` | 失败，15 errors |
| `pnpm test` | 失败，8 failed / 181 passed |
| `pnpm build` | 失败（`tsc -b` 阶段） |

因此“前端四道绿”当前不成立，C2 文档已如实记录，不声称已通过。

### 财务与迁移

- `platform_finance_ledger` / `platform_finance_entries` 在代码中被读写，但仓库无建表迁移；`registry_tools.py:562` 仍有 mac 硬编码路径。
- `scripts/validate_migrations.py --directory agent_platform/storage/postgres` 当前 `valid: false`：135 个 SQL、0 个 checksum sidecar、存在重复编号。B2-05 只要求新迁移自身合法。

## 未完成/需拍板

1. B1-04 实现前：确认 `deploy/local_runtime.py:853-864` 直连 handler 路径纳入网关；确认 `PAUSED→FAILED` 实现方式；确认 `pending_tool_call` 持久化位置。
2. B1-05：`registry_update_agent` 已纳入第五个 L2 工具；三层守护需按加严稿实现，前三层不得 skip。
3. C2：存量清零前不切全量阻断；先清生产目录 23 条，再清测试 444 条；ruff 版本需固定。
4. B2-01：日程承载 `/workspace/tasks?view=schedule`、账承载 `/workspace/finance-ledger` 需用户确认。
5. B2-05/D-07：币种、凭证强制、双人复核、冲正窗口等需用户拍板。
6. 前端四道与 Node 版本需在 20.19.0 环境复验。

## 验证方式

```bash
# 后端门禁（现状应为红，清零后应为 0）
python3 -m ruff check
git ls-files '*.py' | xargs python3 -m ruff check --statistics

# 前端四道（现状应为红）
cd frontend && pnpm lint && pnpm typecheck && pnpm test && pnpm build

# 迁移校验（当前基线 invalid，仅观察）
python3 scripts/validate_migrations.py --directory agent_platform/storage/postgres
```
