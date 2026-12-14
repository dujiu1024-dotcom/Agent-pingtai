# 评审问题清单（2026-12-15）

> 口径：合并六份评审（产品 / 架构 / 后端 / 前端 / 运维 / 测试），同类归并、去重，保留可执行证据。测试评审已到，其新增 9 条已并入（B-12、B-13、F-05～F-08、G-06～G-08）。
>
> 复核基准：本工作区快照 `9964492`。四路修复分支尚未合并，因此修复报告里的「已修」在本清单统一标为 `已修·待复验`；我在快照中仍能看到迁移 26 组重号、0 个 `.sha256`、`validate_migrations.py` 返回 161 个 issue、`registry_tools.py:562` 硬编码路径。合并后以复验结果为准，不把报告当既成事实。
>
> 严重度：**S0** = 阻断 J1/J2 主链或触及资金/身份安全；**S1** = 本阶段必须修，但不阻断其他线；**S2** = 登记后置。
>
> 影响：**J1** 一句话派活闭环；**J2** 记账/审计可对账；**J3** 门禁/迁移/发布可信。
>
> 提出者带 **★** = 两个及以上角色共同提出，优先处理。
>
> 测试评审结论：**有条件通过**。四条前置已转为 M0 五数字 + 基线报告（T-01）、J2/J3 断言（§1.1）、四档门禁（T-04）、迁移/网关红变绿闸门（T-07/T-09）；另补两条实测缺陷 B-12、F-08。

## 汇总

| 维度 | 数量 |
| --- | --- |
| 问题总数 | 54（测试评审新增 9 条） |
| S0 / S1 / S2 | 27 / 26 / 1 |
| 多角色共提 | 24（其中 S0 13 条） |
| 已修·待复验 | 2 |
| 在修 | 6 |
| 部分已修 | 3 |
| 已裁决·待执行 / 计划口径已收口 | 13 |
| 待办 | 28 |
| 需用户拍板 | 1 |
| 不修·登记 | 1 |

**多角色共提的 S0（先做这批）**：B-01、B-02、B-03、B-07、C-01、C-03、D-01、D-02、D-03、F-01、A-01、A-02、G-06。

**测试评审实测基线（原文数字，作为 M0 的验收起点）**：495 个测试文件 / 2217 用例；109 个文件收集失败（106 缺可选依赖、3 引已删模块）；9 个 `import db` 文件被 `--ignore` 静默排除，永久失效合计 12 个；标准库档 1650 过 / 93 失败 / 464 跳过 / 109 错误，19 秒；1 条真挂起（`test_langgraph_run_executor.py::test_cancellation_...`）；迁移校验器红且未进任何 workflow；前端 25 个 E2E 全部打桩。

## A. 路由与前端可达性（9）

| ID | 问题 | 证据 | 严重度 | 影响 | 归属 | 状态 | 提出者 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A-01 | 指令中心路由已注册，但 `RouteGuard` 没有分支，落到通用占位页；`QuickStartPage` 全仓未挂载，M1 的「改造」实为「先接线」 | `frontend/src/routes/route-config.ts:31` 注册 `/workspace/quickstart`；`frontend/src/App.tsx:336-420` 无该路径分支，末尾返回 `EmptyState`「业务页面待模块接入」；`frontend/src/features/quickstart/QuickStartPage.tsx:77` 存在但无引用 | S0 | J1 | 前端 | 待办 | ★产品+前端 |
| A-02 | 指令中心提交契约三处不匹配：`priority` 传字符串、registry 路径用复数、提交不带幂等键。当前提交必 422，双击会出两张卡 | `QuickStartPage.tsx:81-83,142-147` 传 `'normal'`；`agent_platform/api/workbench.py:150-152` 要求 int 0–1000 → 422；`QuickStartPage.tsx:102` 调 `/platform/v1/registry/agents`，后端为 `/api/platform/v1/registry/{kind}`（`agent_platform/api/registry.py:52`）；提交体无 `idempotency_key` | S0 | J1 | 前端 | 待办 | ★产品+前端 |
| A-03 | 62 条 canonical 路由中 19 个整页不可达、8 条落 `EmptyState`；前端约 39 个模块/1.1 万行不可达 | 评审（前端）；本仓复核 `route-config.ts` 唯一路径 62 条、`App.tsx:364-405` 直接分支约 30 条；19 个页面缺逐条清单 | S1 | J1 | 前端 | 待办 | 前端 |
| A-04 | 一级导航 7 个，产品要求首页只留「我的事 / 日程 / 账 / 成本」4 入口；「日程」「账」前端无模块，直接做就是两张空卡片 | `route-config.ts` 的 `navigationSections` 为 7 项（home/office/tasks/collaboration/workflow/cost/administration）；`frontend/src/features/home/HomeWorkspace.tsx:259-264` 快捷入口是协作/Workflow/成本/任务；仓内无日程、账页面 | S1 | J1 | 产品+前端 | 待办 | ★产品+前端 |
| A-05 | 单点写入指错文件：`routes.ts` 是死文件；真正冲突是 `route-config.ts` + `App.tsx` 的 if 链，另涉及测试、两个 e2e、`HomeWorkspace.tsx`、导航 CSS、`page-map.md`、`route-contract.md`、E2E 导航断言等 8 类文件；测试评审另指出 M3 会同时动四处且有「39 个页面」硬断言 | 评审（产品/架构/前端/测试）；本仓只有 `frontend/src/routes/route-config.ts`，无 `routes.ts`；`App.tsx:336-420` 为 if 链；测试评审要求四处同 PR 绿 | S1 | J1 | 产品+架构+前端+测试 | 已裁决·待执行 | ★产品+架构+前端+测试 |
| A-06 | `RouteGuard` 用 if 链硬编码，新增页面必动 `App.tsx`；M0 缺一次「改表驱动」的串行重构 | `App.tsx:364-405` 连续 if；`route-config.ts` 已有 `pageId/owner/title` 元数据但未用于渲染 | S1 | J1 | 前端 | 待办 | 前端 |
| A-07 | Playwright 实跑 7 失败 1 通过（前端评审口径 26 条中 23 失败），断言对着旧壳；测试评审另测 25 个 E2E 全部打桩，只能证明接线 | 评审（前端/测试）；`frontend/e2e/*.spec.ts` 仍断言旧导航/旧壳；`frontend-ci.yml:56` 另有构建问题 | S1 | J3 | 前端+测试 | 在修 | ★前端+测试 |
| A-08 | CI 执行 `vite build --mode parallel`，Vite 配置无该 mode 分支，产物仍写 `web/static` 并 `emptyOutDir`，随后校验脚本去读 `web/static-parallel`，结构性必挂 | `.github/workflows/frontend-ci.yml:56-59`；`frontend/vite.config.ts:17-20` 固定 `outDir: '../agent_platform/web/static'`；`frontend/scripts/verify-parallel-artifact.mjs:4-7` 期望两个不同目录 | S0 | J3 | 前端+运维 | 待办 | 前端 |
| A-09 | `pnpm lint` = `eslint . && prettier --check .`；eslint 已 0，但 prettier 仍有 142 个文件不合格，门禁仍红；全仓格式化会动 136 个文件约 2.6 万行 | `frontend/package.json:17`；评审（前端） | S1 | J3 | 前端 | 已裁决·待执行 | 前端 |

## B. 派活与任务后端（13）

| ID | 问题 | 证据 | 严重度 | 影响 | 归属 | 状态 | 提出者 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| B-01 | `platform_tasks.agent_id` NOT NULL 且外键到 `platform_agents`；一句话派活判不出人时无地方落卡。计划必须先答「先落卡还是先判人」 | `agent_platform/storage/postgres/028_task_center_interventions.sql:7,27`；`agent_platform/api/workbench.py:137-140` 强制 `agent_id` | S0 | J1 | 后端+架构+产品 | 已裁决·待执行 | ★产品+后端+架构 |
| B-02 | 已有两条派活入口（`POST /workbench/tasks` 要 agent_id、`task_dispatch` 工具），未抽公共 service；M1 若新建第三套会三套并存 | `agent_platform/api/workbench.py:28-31`；`agent_platform/tools/registry_tools.py:214-227` | S0 | J1 | 后端 | 待办 | ★后端+架构 |
| B-03 | `_dispatch_task_handler` 内联直插 tasks/runs、后台 asyncio 轮询回写、异常静默吞、`idempotency_key` 写 NULL、绕开 outbox；不退役就两套并存 | `registry_tools.py:373-409`（直插 tasks/runs）、`:411-499`（后台协程与 `except: pass`）、`:394`（`idempotency_key` 为 NULL） | S0 | J1 | 后端+架构 | 待办 | ★架构+后端 |
| B-04 | 工具执行已接回网关，但本地无审批下发入口；L2 工具会被拒并留 denied 审计——「拦得住」成立，「批了能放行」还差一条链路 | 后端修复报告；`agent_platform/approval/policy.py:80-88` 要求 `approval_id` + digest；仓内无创建审批的 HTTP 入口 | S0 | J1 | 后端 | 部分已修 | 后端 |
| B-05 | `platform_tool_audit` 缺 `call_id`，一次调用的 started/succeeded 无法关联；`run_id` 由 004 补过，`call_id` 仍缺 | `001_platform_core.sql:147-160` 列清单无 `call_id`；`004_tool_audit_run_context.sql:4` 只加 `run_id` | S1 | J2 | 后端 | 待办 | 后端 |
| B-06 | 事卡无结算快照；预算只到 run，不到事卡 | `028:3-30` 无结算列；`016_tenant_quotas_cost.sql:42-62` 按 run 归集；评审（架构/后端） | S1 | J2 | 后端+架构 | 待办 | ★架构+后端 |
| B-07 | J2 数据层断裂：`platform_usage_ledger.task_id` 恒 NULL（settle 参数写死 NULL）；`task_id` 在四张表里两种类型（text/uuid）；外键缺一半；两套用量源口径不同（USD numeric vs micros）。测试评审进一步确认：列在、`task_id` 贯通**没有任何写入方** | `agent_platform/quotas/postgres.py:129-136` 第 9 个参数为 `NULL`；`016:50` 为 `task_id text`；`028:5` 为 `task_id uuid`；无 task 外键；`016:56` 为 `cost_usd numeric`；测试评审（`task_id` 有列无写入方） | S0 | J2 | 后端+架构 | 待办 | ★架构+后端+测试 |
| B-08 | readiness 只查 `platform_quota_budgets`，空库也能报 ready，随后每个请求 500 | `agent_platform/production.py:909-916` 只查一张表；`:1005-1009` 只注册 `postgres/redis/quota_schema` 三项 | S1 | J3 | 后端+运维 | 待办 | ★后端+运维 |
| B-09 | 角色入册若写成数据迁移，新租户永远没有角色；必须幂等 seed 命令或建租户钩子 | 评审（后端）；迁移目录无「建租户后补角色」机制 | S0 | J1 | 后端 | 待办 | 后端 |
| B-10 | 审批消费与副作用执行不同事务；任务事件不走 outbox，重启丢回写 | 评审（架构）；`registry_tools.py:411-499` 进程内回调；`001_platform_core.sql` 有 outbox 但派活未用 | S1 | J2 | 架构+后端 | 待办 | 架构 |
| B-11 | 无 RLS，多租户隔离只靠应用层 `where` | 评审（架构）；135 个迁移无 `ENABLE ROW LEVEL SECURITY` | S2 | — | 架构 | 不修·登记 | 架构 |
| B-12 | **任务执行不落库**：`lease_token` 校验抛 `ValueError` 后被吞，任务停在 `queued`、执行 0 次；测试 `test_workbench_task_runtime.py` 4 失败 | 测试评审：`agent_platform/runtime/workbench_tasks.py:1085` → `lifecycle.py:18` 抛 `ValueError: lease_token must be a positive integer`；异常被吞；测试 4 失败 | S0 | J1/J2 | 后端 | 待办 | 测试 |
| B-13 | **一句话到事卡在后端没有任何入口**：`/workbench/tasks` 要 `agent_id` + `input` 对象，没有「只给一句话」的 API | 测试评审；`agent_platform/api/workbench.py:137-140` 强制 `agent_id` 与非空 input；前端只能先选 Agent 再提交 | S0 | J1 | 后端 | 待办 | 测试 |

## C. 网关与风险分级（3）

| ID | 问题 | 证据 | 严重度 | 影响 | 归属 | 状态 | 提出者 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| C-01 | `ledger_*`（动钱）、`registry_create_agent` / `agent_factory`（动身份）被定为 `INTERNAL_REVERSIBLE`，授权函数恒真，任何 Agent 可执行——与「钱/装/身份永久不开放」正面冲突 | `agent_platform/approval/policy.py:16-20,89`（L1 默认 allowed）；`registry_tools.py:548-550`（`_tenant_roles_allowed` 恒 `True`）；`:1130-1138`（create_agent 为 L1）、`:1163-1199`（ledger 工具为 L1） | S0 | J2/安全 | 后端+架构 | 待办 | ★架构+后端 |
| C-02 | `platform_finance_ledger` / `platform_finance_entries` 在 135 个迁移里零出现（从未建表），但四个记账工具已在模型工具表；一句话会命中然后 `UndefinedTable`。历史数据在 JSON，新代码又强制凭证 | 迁移目录 grep 0；`registry_tools.py:596-619` 直接查 `platform_finance_ledger`；`:1163-1199` 注册了 `ledger_create/add_entry/query/report`；`:637-680` 强制 `proof_file_id` | S0 | J1/J2 | 后端 | 待办 | 后端 |
| C-03 | 审批网关只覆盖工具执行，未覆盖派活/账本等生产副作用路径；未覆盖路径仍可绕 | 后端修复报告（工具执行已接回）；`registry_tools.py` 的派活/账本 handler 直接执行；评审（架构） | S0 | J2 | 后端 | 部分已修 | ★后端+架构 |

## D. 迁移与数据（8）

| ID | 问题 | 证据 | 严重度 | 影响 | 归属 | 状态 | 提出者 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| D-01 | 135 个迁移有 26 组编号重复，runner 按文件名排序，重复序号下顺序不确定；`IF NOT EXISTS` 掩盖冲突 | 本仓按编号字段去重计数 → 26 组重复；`scripts/validate_migrations.py` 当前 `duplicate_number` 26 | S0 | J3 | 运维 | 在修（报告已重排，待合并） | ★运维+架构 |
| D-02 | 0 个 `.sha256` 指纹；校验器**没进任何 workflow**；当前 `validate_migrations.py` 返回 161 个 issue（135 missing_checksum + 26 duplicate），0 个 down 迁移 | 本仓统计 `.sha256` 文件数 → 0；运行校验器输出 `valid:false, 161`；测试评审确认未进 workflow；评审（架构/运维/测试） | S0 | J3 | 运维 | 在修 | ★架构+运维 |
| D-03 | 迁移改名与账本主键冲突：`platform_schema_migrations` 以完整文件名为 PK，改名后旧名查不到 → 重放 DDL；必须统一拍板 | `scripts/migrate_postgres.sh:18-22`（PK `migration_name`）、`:63-74`（按名查、checksum 不符 `\quit 3`）；评审（运维） | S0 | J3 | 运维+架构 | 已裁决·待执行 | ★运维+架构 |
| D-04 | 迁移非增量安全实证：`060` 用 `CREATE TABLE IF NOT EXISTS` 盖掉 `048/058` 已建列，文件自己注释承认无法 reconcile | `060_run_context_snapshots.sql:1-24`（注释与 `ADD COLUMN IF NOT EXISTS`）；`048_run_context_snapshots.sql:3`；`058_run_context_snapshots.sql:3` | S1 | J3 | 运维+架构 | 待办 | 架构 |
| D-05 | 迁移不可变机制未落：无「冻结后只增不改、从 canonical 最大编号 +1 顺延」规则，无空库全量基线，无侧车校验流水线（评审口径是「111 起」，实际起点应以重排后最大编号为准） | 评审（架构）；`validate_migrations.py` 只做文件名/指纹，未接 CI；无机制文档；当前最大编号 110、135 个文件 | S1 | J3 | 运维+架构 | 待办 | 架构 |
| D-06 | 改名后 `tests/` 8 个文件 30 处、`docs/` 726 处仍引旧迁移名；`run_feishu_listener.sh` 一处硬编码路径 | 运维修复报告；本仓 `scripts/run_feishu_listener.sh` 待复核 | S1 | J3 | 运维 | 待办 | 运维 |
| D-07 | 仓库含明文密钥；已移除并改启动注入，但真实轮换需用户本人操作，历史提交仍可能含密钥 | 运维修复报告 | S0 | 安全 | 运维+用户 | 需用户拍板 | 运维 |
| D-08 | 多处硬编码 macOS 路径；`registry_tools.py:562` 的 `LEDGER_ROOT` 仍是模块级常量，环境变量盖不住 | `agent_platform/tools/registry_tools.py:556-573`（`LEDGER_ROOT = "/Users/longyi/FDE工程/finance"`）；`deploy/local_app.py`（评审） | S1 | J3 | 后端+运维 | 部分已修 | ★后端+运维 |

## E. 配置与冷启动（5）

| ID | 问题 | 证据 | 严重度 | 影响 | 归属 | 状态 | 提出者 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| E-01 | 冷启动三件套：`.env` 无人加载、跨域校验前后矛盾、DSN 三套写法 | 后端修复报告（已修）；本仓配置实现待复验 | S0 | J3 | 后端 | 已修·待复验 | 后端 |
| E-02 | `AUTH_ENABLED` 死配置：生产示例 false、生产校验要求 true、compose 不转发 | `deploy/.env.production.example:40`；`agent_platform/production_config.py:68-73`；`deploy/compose.yaml` 无 `AUTH_ENABLED` | S0 | J3 | 运维 | 待办 | 运维 |
| E-03 | 生产入口会 fallback 到本地装配；`LEDGER_ROOT` 为模块级常量 | 评审（运维）；`registry_tools.py:562` | S1 | J3 | 运维+后端 | 待办 | 运维 |
| E-04 | 冷启动只能在 CI 的 PG16 容器验；沙箱装不上 `requirements-platform.txt`（`cryptography>=50,<51` 无可用版本），当前无冷启动证据 | 评审（运维）；`requirements-platform.txt`；沙箱安装失败记录 | S1 | J3 | 测试+运维 | 待办 | ★运维+测试 |
| E-05 | M4 前置未入计划：生产容器 `read_only` + `cap_drop ALL` + 无宿主卷 → 电脑控制必须单列 service；egress 白名单；secret file；沙箱 `network=none` 不许为它放开 | 评审（运维） | S1 | J3 | 运维+架构 | 已裁决·待执行 | 运维 |

## F. 门禁与测试（8）

| ID | 问题 | 证据 | 严重度 | 影响 | 归属 | 状态 | 提出者 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F-01 | CI 主命令必失败，所有 PR 无法以绿为准 | 评审（测试/运维）；四路修复报告 | S0 | J3 | 测试+运维 | 在修 | ★测试+运维 |
| F-02 | 测试基线是红的且有两套假绿：495 个文件/2217 用例；109 个文件收集失败（106 缺可选依赖、3 引已删模块）；另有 9 个 `import db` 文件被 `addopts --ignore` 静默排除 → 永久失效 12 个；CI 的 `unittest discover` 不读 addopts，会直接红。标准库档实跑 1650 过 / 93 失败 / 464 跳过 / 109 错误，19 秒 | 测试评审实测；本仓 `pyproject.toml` 的 pytest 配置与 CI `unittest discover` 口径不一致 | S0 | J3 | 测试 | 在修 | 测试 |
| F-03 | J3 不是「未达成」而是「不成立」：4 条流水线因引用不存在的脚本结构性红，1 条僵尸流水线 | 运维修复报告（已修 19 处引用、删 1 条） | S0 | J3 | 运维 | 在修 | 运维 |
| F-04 | 前端 typecheck 13 / lint 14 / vitest 8 失败已清零（typecheck 0、eslint 0、vitest 34 文件 195 用例全绿） | 前端修复报告；注意 `pnpm lint` 仍含 prettier，见 A-09；测试基线另见 F-02 | S1 | J3 | 前端 | 已修·待复验 | 前端 |
| F-05 | **一条真挂起**：`test_langgraph_run_executor.py::test_cancellation_...` 无限等待；CI 单 job 45 分钟且无 per-test timeout，会被它拖死 | 测试评审实测 | S0 | J3 | 测试 | 待办 | 测试 |
| F-06 | 跳过不干净：435 条跳过里约 162 条是「代码漂移后自认跳过」（`KeyError task_id` 28 条、`Dependencies not present in this repo refactor` 39 条等） | 测试评审实测 | S1 | J3 | 测试 | 待办 | 测试 |
| F-07 | 前端 25 个 E2E 全部打桩，只能证明接线，不能证明真实栈行为；与 `tests/` 的「假绿」是同一类问题 | 测试评审 | S1 | J3 | 前端+测试 | 待办 | ★前端+测试 |
| F-08 | `test_postgres_migration_script.py` 期望退出码 2、实际 1，是无 psql 环境导致的假红；不加 skip 条件，标准库档永远红 | 测试评审实测 | S1 | J3 | 测试 | 待办 | 测试 |

## G. 计划与产品（8）

| ID | 问题 | 证据 | 严重度 | 影响 | 归属 | 状态 | 提出者 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| G-01 | J1 不可测，「不用点第二下」没定义 | 评审（产品）；本计划已给口径：冷启动、本人操作、一句输入、≤1 次确认、≤10 秒、≤3 次交互，卡答「派给谁 / 为什么 / 做到什么算完」 | S0 | 计划 | 产品 | 已修（口径入计划） | 产品 |
| G-02 | M0 缺「基线可运行」判据 | 评审（产品/测试）；本计划给出 5 个可复现数字 + 进版本库的基线报告 + 6 项可打勾清单 | S1 | 计划 | 产品+运维+测试 | 已修（入计划） | ★产品+运维 |
| G-03 | 旧功能直接删会破坏深链与肌肉记忆；产品要求藏不删，前端要求删除单独立项 | 评审（产品/前端） | S1 | 计划 | 产品+前端 | 已裁决·待执行 | ★产品+前端 |
| G-04 | 计划正文缺「什么情况下不许发」5 条硬条件；回滚未演练 | 评审（运维） | S1 | 计划/J3 | 运维 | 已修（条件入计划）/回滚待办 | 运维 |
| G-05 | 「好用」三句未进验收：10 秒内知道下一步；失败时看到「为什么 + 我能做什么」；同一件事不用说第二遍 | 评审（产品） | S1 | 计划 | 产品 | 已修（入 M1a 验收） | 产品 |
| G-06 | J2/J3 还是「目标句」不是「断言句」：J2 现在最多叫「每次工具调用可对账」，不叫「每一步」；派活决策、跳过/降级、任务状态跃迁都没有独立记录，按事卡查成本也查不出来 | 测试评审 | S0 | 计划 | 测试+产品 | 已修（J2-1～J2-4、J3-1～J3-4 入计划） | ★产品+测试 |
| G-07 | M1 缺三类行为定义：判不出 Agent、输入不完整、一句话含多个意图；不定这些，测试写不出期望 | 测试评审 | S0 | 计划 | 测试+产品 | 已修（写入 M1a-3/M1a-5） | 测试 |
| G-08 | M3 会同时动四处：`route-config.ts`（测试评审写作 `routes.ts`）、`page-map.md`、`route-contract.md`、E2E 导航断言；且有一条「39 个页面」硬断言，不同步改，收敛当天就红 | 测试评审；本仓无 `routes.ts`，实际为 `route-config.ts` | S1 | 计划 | 测试+前端 | 已修（写入 M3-1） | ★测试+前端 |

## 与「已落地修复」的对应关系

| 修复线 | 报告结论 | 本清单对应 | 复验要求 |
| --- | --- | --- | --- |
| 后端 | 工具执行接回 `SupervisedToolGateway`；审批消费补 `run_id`；配置归口；40 测试全过 | B-04、C-03、E-01 | 合并后跑 8 例 L0/L1/L2 矩阵 + 32 例配置/接线测试；L2 需有「批了能放行」用例 |
| 前端 | AuthProvider 挂载；typecheck/eslint/vitest 清零；错误体解析兼容；侧边栏去重 | F-04、A-07 | `pnpm lint` 仍含 prettier，不能只看 eslint；e2e 旧断言未修 |
| 运维 | 135 迁移重排 + 指纹，校验器 `valid:true`；19 处无效引用修复；plist 密钥移除 | D-01、D-02、D-03、D-06、D-07、F-03 | 当前快照未合并；合并后复跑校验器、空库全量、存量库 alias 演练；真实轮换需用户操作 |
| 测试 | 已给出实测基线；认为清理与立基线仍未收口 | F-02、F-05～F-08、B-12、B-13、G-06～G-08 | 按 5 个数字 + 基线报告验收；允许退回修复，红着合入不算收口 |

## 最该先处理的 10 条（按依赖与风险排序）

1. **B-12**：任务执行不落库（`lease_token` 异常被吞），直接卡 M1/M2，先修再谈派活。
2. **B-01 + B-13 + R2**：先落「待指派事卡」再判人，同时补「只给一句话」的后端入口。
3. **D-03 + R1**：迁移改名与账本主键二选一，先定规则再动 135 个文件。
4. **B-03**：内联派活退役，否则新旧两套永远并存。
5. **C-01**：动钱/动身份工具降为 L3 或下线，先堵安全口子。
6. **C-02**：四个记账工具先摘除或建表，避免一句话命中 `UndefinedTable`。
7. **A-01 + A-02**：指令中心接线 + 契约三错，J1 的门面。
8. **B-07**：`usage.task_id` 写入方、类型统一、查询维度与容差，J2 对账的地基。
9. **D-01 + D-02**：迁移重号、指纹与校验器进 workflow，发布可信的地基。
10. **F-05 + F-01～F-03**：挂起与四档门禁，先让 CI 不会 45 分钟被拖死。

## 明确不做（登记，不占本期）

- B-11 RLS：本期不做，等 J1/J2 稳定后单独立项。
- A-09 全仓 prettier：不做 136 文件/2.6 万行格式化；只对改动文件跑 prettier，存量另立批次。
- 财务账完整会计功能：M2b 只做建表、历史 JSON 迁移、工具可用与 L3 管控，不做报表/凭证体系。
- 旧页面物理删除：M3 只藏不删，删除单独立项。
- 电脑控制实现：M4 只做边界设计与发布闸门，不实现。
- 新增 `--ignore` 当止血：禁止；`--ignore` 名单改成「已定性清单（删/改/存档）」，新增必须带 issue 与原因。
