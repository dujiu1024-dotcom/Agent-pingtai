# 新远端基线核对（9964492 → 新 HEAD）

> 只读核对。唯一新增文件为本报告，未修改任何受版本控制的文件，未提交、未推送。
> 所有数据均为本次实查/实跑，未沿用旧报告。时间：2026-12-15（Asia/Shanghai）。

## 阶段性结论（先看这里）

1. **远端确实变了**：`9964492` → `4ef79d3`（用户推送 2 个提交：`fda9d08` 功能迭代 + `4ef79d3` 合并）。
2. **但四路修复一项都没进新基线**：工具网关（`REGISTRY_TOOL_HANDLERS` 直连仍在）、迁移校验（135 个 SQL / 0 个指纹 / 26 组重号，校验器退出码 1）、前端（有改动但与本团队四路分支无关）、测试基线（`import db` 仍 8 个文件）。
3. **新基线引入了比原问题更严重的可运行性缺陷**：`agents`、`clients`、`company` 三个目录被替换成**指向 `/Users/longyi/AI公司/` 的符号链接**，仓库里这三块的正文全部被删除 —— 换机/换人 clone 后这三目录直接悬空。
4. **密钥仍在仓库里**，且本次推送新增 `sk-` 明文一处（`com.fde.feishu-listener.plist`）。

---

## A. 现状（已实查）

| 项 | 值 |
|---|---|
| HEAD sha | `4ef79d39b8f1b43725c226c03a68855c73baa5ae` |
| 当前分支 | `trae/agent-0d7459714f1e2efb` |
| `git rev-list --count HEAD` | **1**（浅克隆 depth=1 时的原始结果，见下方说明） |
| `git rev-parse --is-shallow-repository` | `true` |
| `origin/main` | `4ef79d3`（与本地 HEAD 一致） |

`git log --oneline -10`（加深历史后）：

```
4ef79d3 merge: sync github remote changes (PR #1094 #1095)
fda9d08 chore: 项目清理与功能迭代
9964492 fix(frontend): prevent page overflow and improve responsive layouts (#1095)
6650df5 LINE4-T01: add complete local env template and lifecycle scripts (#1094)
bcd0ce3 docs: convert system overview into paginated presentation
a6b8ba1 docs: add plain-language system overview page
113a3d0 fix(runtime): reject stale Run lease writes with fencing tokens (#1092)
14ec9a5 fix(runtime): require fencing tokens for Run lease writes (#1090)
524028e test(ops): lock live Metrics Health Scheduler API contracts (#1093)
b4b5a3b fix(migrations): restore read-only migration validator (#1091)
```

**关于「提交数还是 1」的判断说明（重要）**：`git fetch` 后 `rev-list --count HEAD` 确实是 1，但这是 `depth=1` 浅克隆造成的假象，不能据此判定"远端没变"。硬证据是 HEAD sha 从旧基线 `9964492` 变成了 `4ef79d3`，且 `9964492` 在原始克隆里根本不存在。为拿到差异，执行了 `git fetch --depth=60 origin main`（只加深本地对象库，不动工作区），之后：

- `git rev-list --count HEAD` = **217**（仍受 depth=60 限制，真实总数更大，不可得）
- `git merge-base --is-ancestor 9964492 HEAD` → **9964492 是 HEAD 的祖先**（快进关系，无分叉）
- `git rev-list --count 9964492..HEAD` = **2**

## B. 差异规模（已实查）

`git diff --stat 9964492..HEAD | tail -5`：

```
 frontend/src/styles-restored.css                   | 5981 ++++++++++++++++++++
 frontend/tmp-probe.mjs                             |   18 +
 run_bots.py                                        |  122 +
 ...57\345\212\250\346\234\215\345\212\241.command" |   24 +-
 81 files changed, 11694 insertions(+), 11710 deletions(-)
```

| 指标 | 值 |
|---|---|
| 变更文件数 | **81** |
| 新增行 | **11694** |
| 删除行 | **11710** |
| 新增文件 | **17** |
| 删除文件 | **44** |
| 修改文件 | **20** |
| 二进制文件 | 4 |

按顶层目录分布（每目录变更路径数）：

| 顶层目录 | 变更路径数 |
|---|---|
| `clients/` | 22 |
| `agent_platform/` | 19 |
| `agents/` | 15 |
| `frontend/` | 13 |
| 根目录文件（`agents`/`clients`/`company`/`run_bots.py`/`启动服务.command`） | 5 |
| `company/` | 5 |
| `deploy/` | 1 |
| `agency/` | 1 |

净增删接近抵消（+11694 / −11710），主要来自「删掉目录正文、新增一个同名符号链接」和前端 CSS 重排。

### B 附：最需要警惕的三类变化

1. **目录被符号链接替换（阻断级）**
   ```
   :000000 120000 0000000 5b5dbf4 A	agents
   :100644 000000 8839ac0 0000000 D	agents/auditor/ROLE.md
   ...
   :000000 120000 0000000 1d00041 A	clients
   :000000 120000 0000000 1d00041 A	company
   ```
   工作区实际为：
   ```
   agents  -> /Users/longyi/AI公司/agents
   clients -> /Users/longyi/AI公司/clients
   company -> /Users/longyi/AI公司/company
   ```
   `agents/` 下 15 个 `ROLE.md`、`clients/` 下 22 篇客户文档、`company/` 下 5 篇文档**全部从仓库删除**，只剩指向用户本机 macOS 路径的软链。任何 CI、Docker 构建、其他同事 clone 都会看到断链。
2. **前端调试残留**：新增 `frontend/tmp-probe.mjs`（18 行）、`frontend/src/styles-restored.css`（5981 行）、`frontend/src/styles-polish.css`，命名看不出归属，需前端确认是否该进主干。
3. **新增运行时文件**：`deploy/local_worker.py`、`run_bots.py`、`agent_platform/api/route_health.py`、`agent_platform/feishu/keeper_commands.py`（459 行）、`agent_platform/tools/handlers/__init__.py` —— 属业务/后端范围，我只标注存在，不评价实现。

## C. 五个落点当前状态（已实查）

### C1 迁移：**未修复，且更糟**

- `agent_platform/storage/postgres/`：`*.sql` = **135 个**，`*.sql.sha256` = **0 个**
- `python3 scripts/validate_migrations.py` → **退出码 1**（脚本存在，可正常执行；不是脚本缺失）
- 输出：`valid=false`，`migration_count=135`，`verified_checksum_count=0`，`issues` 共 **161 条**
  - `duplicate_number`（重复编号组）：**26 组**
  - `missing_checksum`（缺指纹）：**135 条**（覆盖全部 SQL）
- 重号示例：`011`(2)、`021`(2)、`025`(2)、`037`(2)、`038`(3)、`041`(3)、`044`(4)、`077`(3)、`079`(3)、`104`(2)
- 判断：迁移指纹体系**完全未落地**，「只读校验器」能被 `#1091` 恢复运行，但仓库内容一条都过不了。

### C2 工具执行：**未修复**

`deploy/local_runtime.py`（47400 字节）仍有 3 处直接使用 `REGISTRY_TOOL_HANDLERS`，绕开网关：

```
54:    REGISTRY_TOOL_HANDLERS, tool_schemas_for_llm,   # 直接 import
523:    return dict(REGISTRY_TOOL_HANDLERS)              # 直接暴露全量 handler
784:    handler = REGISTRY_TOOL_HANDLERS.get(...)        # 直接取 handler 执行
853:    handler = REGISTRY_TOOL_HANDLERS.get(tool_name)  # 直接取 handler 执行
```

全仓仅 `agent_platform/tools/registry_tools.py` 与 `deploy/local_runtime.py` 引用该符号。

### C3 网关签名：**未修复**

`agent_platform/tools/gateway.py`（445 行）：

```python
28:    async def consume(
29:        self, *, tenant_id: str, approval_id: str, action_digest: str,
30:        policy_version: str = "1",
31:    ) -> bool:
```

- `consume` **不带 `run_id`**（只有 tenant_id / approval_id / action_digest / policy_version）
- 全文件 **无 `inspect.isawaitable`、无 `iscoroutine`、无 `awaitable` 字样** → **不支持同步授权器**
- 对照：`run_id` 在文件中出现 24 次，但都在 `AuditSink.record(...)` 与 `ToolExecutionContext` 上，不在 `consume` 上。

### C4 硬编码 `/Users/longyi`：**未修复**

| 文件 | 命中 |
|---|---|
| `deploy/local_app.py` | 1 处，第 13 行 `"LOCAL_OBJECT_STORAGE_DIR", "/Users/longyi/.fde-local-data/files"` |
| `agent_platform/tools/registry_tools.py` | 1 处，第 562 行 `LEDGER_ROOT = "/Users/longyi/FDE工程/finance"` |
| `agent_platform/feishu/keeper_commands.py` | **本次新增文件**，同样含 `/Users/longyi` |

- `local_app.py` 那处已用 `os.environ.get("LOCAL_OBJECT_STORAGE_DIR", ...)` 包裹，**理论上可被环境变量覆盖**，默认值仍不可移植但不再"换机必坏"；`registry_tools.py:562` 的 `LEDGER_ROOT` 是**裸常量，无 env 覆盖**，是真正换机必坏的硬编码。

### C5 密钥与失效测试：**未修复**

plist 实际是 **3 个**（任务描述说 2 个）：

| 文件 | 结论 |
|---|---|
| `deploy/service/com.fde.platform.plist` | 第 71、75 行含 `sk-EdnEKrd7LsBGXn1taoaPf2mwcFzVNFO4`（明文，2 处） |
| `deploy/service/com.fde.feishu-listener.plist` | 第 44 行 `FEISHU_APP_SECRET` key，第 49 行值为明文 `sk-EdnEKrd7LsBGXn1taoaPf2mwcFzVNFO4` |
| `deploy/service/com.fde.watchdog.plist` | 未命中 `sk-` / `FEISHU_APP_SECRET` |

- 同一把 `sk-` 密钥在平台与飞书监听两个服务里复用。
- `tests/` 中仍 `import db` 的文件 **8 个**：`test_feishu_commands.py`、`test_concurrency.py`、`test_blackboard.py`、`test_erd.py`、`test_message_gate.py`、`test_vectors.py`、`test_sync.py`、`test_memory.py`。

---

## D. 单一门禁结果：**未跑完（挂起），完整 Ran/skipped/OK 不可得**

命令：`python3 -m unittest discover -s tests -t . -q`（未跑前端、未跑需外部服务的用例）

| 观察 | 数据 |
|---|---|
| 第 1 次（`-q`，后台） | 跑到 **5m59s** 仍无输出被终止；`user 1.914s / sys 0.196s`，进程阻塞在 `epoll_wait`，**CPU 时间 1.9s 之后不再增长**，无子进程 |
| 第 2 次（`-v`，90s 上限） | 打印 **277** 条用例结果：`ok=217`、`ERROR=29`、`FAIL=9`，随后卡死 |
| 卡死位置 | `tests.test_delegation_task_center_executor.TaskCenterChildRunExecutorTests.test_parent_cancellation_during_submit_cancels_persisted_child` —— 行尾停在 `... ` 没有 ok/ERROR |
| 单跑该用例（40s 上限） | **同样挂起**，无任何结果输出 |

结论：**D 项失败在"用例挂起"这一步，不是断言失败**。挂起点在 `test_delegation_task_center_executor`（字母序 d 段，说明整轮连一半都没跑到），表现为等待一个永不返回的异步结果（epoll_wait 无唤醒）。

- 已得到的部分数字（可引用）：在挂起前共执行 277 条用例，`ok 217 / ERROR 29 / FAIL 9`。
- 不可得：完整 `Ran N tests` / `skipped` / 总耗时 / 最终 OK 或 failures 判定 —— 原因是用例挂起导致进程无法自然结束，需人工 kill。
- 未做归因：是否为本地无 PG/Redis 导致 durable run 永远不返回，**没有取到代码级证据，不下结论**。

## E. 结论

### E1 新远端是否已包含四路修复：**四路全部没有**

| 修复线 | 实查证据 | 判定 |
|---|---|---|
| 工具网关 | `gateway.py:consume` 无 `run_id` 形参；全文无 `inspect.isawaitable`/`iscoroutine`；`deploy/local_runtime.py` 仍 3 处直取 `REGISTRY_TOOL_HANDLERS`（523/784/853） | **未包含** |
| 迁移 | 135 个 `.sql` / 0 个 `.sha256`；`validate_migrations.py` 退出码 **1**，161 条 issue（重号 26 组 + 缺指纹 135 条） | **未包含** |
| 前端 | 新推送动了 13 个 `frontend/` 文件，但是 `styles-restored.css`(5981 行)、`styles-polish.css`、`tmp-probe.mjs` 及 `main.tsx` 一行引用，属于用户侧样式重排与调试残留；`tmp-probe.mjs` 是探针脚本不该进主干 | **未包含**团队前端分支内容（旧基线 `9964492` 本身就是 `#1095` 前端修复，容易被误认为"前端已修"） |
| 测试基线 | `9964492..HEAD` 对 `tests/` 改动 **0 个文件**；`import db` 仍 8 个文件；整体门禁在 delegation 用例挂起 | **未包含** |

### E2 四个分支 rebase 到新 HEAD 的冲突面

**规模无法实算**，原因：本环境只有 `main` 与 `trae/agent-0d7459714f1e2efb` 两个本地分支，`9964492..HEAD` 之间只有用户 2 个提交；四个修复分支不在本仓库（`git ls-remote --heads origin` 列出的远端分支里也没有对应命名）。要精算需把四个分支推上来或在团队各自工作区对 `4ef79d3` 试 rebase。

可给的**证据化估计**（依据：新推送 81 个文件中，与五个落点重叠的只有 `agent_platform/tools/registry_tools.py` 1 个，外加新增 `agent_platform/tools/handlers/__init__.py`、`deploy/local_worker.py`）：

- `gateway.py` / `deploy/local_runtime.py` / `deploy/local_app.py` / `agent_platform/storage/postgres/` / `scripts/validate_migrations.py` / `tests/` 在新推送中改动数均为 **0** → 迁移分支、测试基线分支**文本层面大概率零冲突**。
- **最可能撞的三个文件**：
  1. `agent_platform/tools/registry_tools.py` —— 用户新增 `register_tool_def()`（+92 行，允许插件在 import 时往全局 `REGISTRY_TOOL_HANDLERS` 注册），而团队这边要清直连、改 `LEDGER_ROOT` 硬编码，都在同一文件同一区域 → **必然撞，且是语义冲突而非纯文本冲突**。
  2. `agent_platform/tools/gateway.py` —— 本推送未改，但工具的 `ToolDefinition`/handler 签名定义在此；用户新增的插件机制 `from agent_platform.tools.gateway import ToolDefinition`，团队改 `consume(run_id)` 会动同一文件 → **中等概率**。
  3. `deploy/local_runtime.py` —— 本推送未改，**文本零冲突**，但新增的 `deploy/local_worker.py` 会形成"两份执行入口"，改造后要同步，属于**语义重复风险**。
- 备选风险位：`agent_platform/storage/postgres/`（迁移分支要补 135 个 `.sha256` 并重排 26 组重号；本次 0 改动 → 低）。

### E3 用户版本与团队做法不一致的地方（虽未合入，但方向已分叉）

1. **扩展工具的方式相反**：用户走"插件注册表 + 运行时改全局 dict"（`register_tool_def`，只禁止覆盖核心条目）；团队走"任何工具执行必须能过网关（租户/审批/审计/配额）"。插件注册只解决"怎么加工具"，**没解决"加了之后受不受约束"**——`local_runtime.py` 仍是直接 `REGISTRY_TOOL_HANDLERS.get(name)` 执行，插件注册进来的工具一样绕过网关。
2. **可移植性倒退**：`agents`/`clients`/`company` 变成指向 `/Users/longyi/AI公司/` 的软链，正文从仓库删除。这是比 `local_app.py` 默认值更硬的换机故障（断链，而非路径不可用），任何 CI/Docker/他人 clone 直接坏。
3. **硬编码未收敛反而增加**：新增的 `agent_platform/feishu/keeper_commands.py`（459 行）同样带 `/Users/longyi`，现在是 3 个文件命中。
4. **密钥仍未清**：同一把 `sk-EdnEKrd7...` 明文出现在 `com.fde.platform.plist`（2 处）与 `com.fde.feishu-listener.plist`（`FEISHU_APP_SECRET` 的值），平台与飞书监听复用一把 key。

### E4 建议的下一步（不改代码，仅排期建议）

1. **P0**：`agents`/`clients`/`company` 软链回滚成实体目录（或移出仓库并写入 `.gitignore`）——这是当前唯一"别人 clone 就坏"的问题。
2. **P0**：轮换 `sk-EdnEKrd7...`，plist 改为从 env 读取；`git filter-repo`/BFG 清历史另行评估。
3. **P1**：四路分支在新 HEAD 上试 rebase，先只 rebase 迁移分支（零冲突、价值最高），再处理 `registry_tools.py` 的语义冲突（决定保留插槽还是保留网关强制）。
4. **P1**：`test_parent_cancellation_during_submit_cancels_persisted_child` 单测挂起需后端定位；在此之前 D 项门禁在 CI 里也会超时，不能作为发布闸门。

---

## 附：本次操作留痕（只读证据）

- 只执行了读命令与 `git fetch`（`--prune --tags` 与 `--depth=60 origin main`，仅更新 `.git` 对象库，未 checkout、未改工作区）。
- 未修改任何受版本控制的文件；本报告 `_baseline_check_2026-12-15.md` 是唯一新增文件（untracked）。
- 唯一改动到本机的是 `/tmp/ut_verbose.txt`（测试输出临时文件）。
- 环境限制：沙箱无 docker，未做任何容器/编排层面验证。
