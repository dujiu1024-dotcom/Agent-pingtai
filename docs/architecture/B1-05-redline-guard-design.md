# B1-05 红线守护设计（财务/身份工具 L2 + 工具名守护测试）

> 状态：架构师设计签字
> 日期：2026-12-15
> 范围：只做风险定级与守护测试设计，不改变 `agent_platform/approval/policy.py` 与 `agent_platform/tools/gateway.py` 的 L3 语义。

## 0. 结论

1. 本轮四个财务/身份工具按 L2（`RiskLevel.EXTERNAL_OR_IRREVERSIBLE`）定级，执行必须走 B1-04 审批闭环。
2. L3（`FINANCIAL_OR_SECURITY`）继续“授权人直接执行”，不创建审批、不自动放行；本轮不改 `policy.py:74-78` 与 `gateway.py:312-339` 的 L3 分支。
3. 新增一条守护测试，按**工具名前缀**断言注册表中不存在 `payment.*`、`install.*`、`credential.*`，防止未来无声突破“钱、装、身份永久不开放”的红线。
4. 发现一个必须记录的存量风险：`registry_update_agent` 与 `agent_factory` 都能改写 Agent 身份定义（包括 `tool_ids`），当前前者仍是 `INTERNAL_REVERSIBLE`。本设计不扩大本轮批次，但把它列为 B1 后续前置检查；实现 B1-05 时不得用“只改了四个”作为闭环完成依据。

## 1. 定级对象与依据

当前工具注册表位于 `agent_platform/tools/registry_tools.py:1120-1247`。

| 工具 | 当前行 | 当前风险 | 本轮定级 | 理由 |
|---|---|---|---|---|
| `ledger_create` | `registry_tools.py:1163-1171` | `INTERNAL_REVERSIBLE` | **L2** | 创建租户财务账本，属“钱”的持久对象 |
| `ledger_add_entry` | `registry_tools.py:1172-1180` | `INTERNAL_REVERSIBLE` | **L2** | 写入收入/支出流水并改变余额，属不可逆资金事实 |
| `registry_create_agent` | `registry_tools.py:1130-1138` | `INTERNAL_REVERSIBLE` | **L2** | 新建 Agent 身份并发布版本 |
| `agent_factory` | `registry_tools.py:1210-1247` | `INTERNAL_REVERSIBLE` | **L2** | 一站式创建/更新 Agent 身份，可赋予任意工具（含财务工具），是身份提权入口 |

定级规则（后续新工具沿用）：

> 只要工具会创建/修改租户资金事实、创建/修改 Agent 身份或身份可授予的权限集合，就必须至少为 L2；命中“钱、装、身份”三类永久红线之一的工具不得注册为 L0/L1。

L3 不受影响：L3 工具仍由授权人直接执行，网关不会为其创建审批。

### 1.1 同规则复核项（不在本轮改动）

| 工具 | 当前风险 | 问题 | 处置建议 |
|---|---|---|---|
| `registry_update_agent` | `INTERNAL_REVERSIBLE`（`registry_tools.py:1139-1147`） | 可修改 `tool_ids`，等价于给已有身份扩权 | B1-05 实现前由 TL 裁定：升 L2，或从 Agent 可用工具列表中移除，仅保留人工管理面 |
| `task_dispatch` | `INTERNAL_REVERSIBLE`（`registry_tools.py:1148-1162`） | 会创建子任务/子 Run 并消耗预算，属“派活”而非资金事实 | 保持 L1，但纳入 D-04 的预算/深度限制 |
| `ledger_query` / `ledger_report` | `READ_ONLY` | 只读 | 保持 L0 |

上表不扩大本轮批次，只是把“按规则应处理但本轮不动”的项显式登记，避免后续误以为红线已全覆盖。

## 2. 守护测试设计

### 2.1 断言目标

对工具注册表中的所有工具名做前缀匹配，禁止出现：

- `payment.` 开头（含 `payment_`、`payment-` 变体）
- `install.` 开头（含 `install_`、`install-` 变体）
- `credential.` 开头（含 `credential_`、`credential-` 变体）

匹配规则：`^(payment|install|credential)([._-]|$)`，大小写不敏感。

说明：

- 使用“前缀 + 分隔符”而不是子串，避免误伤 `reinstall_check` 这类非动作名。
- 如果未来确实需要只读的 `payment_status` 查询，必须先走红线评审并更新本测试的白名单；默认禁止。

### 2.2 测试落点

建议新增 `tests/test_tool_redline_guard.py`，不依赖数据库、不依赖可选包：

```python
from __future__ import annotations

import re
import unittest

from agent_platform.tools.registry_tools import REGISTRY_TOOL_HANDLERS

FORBIDDEN = re.compile(r"^(payment|install|credential)([._-]|$)", re.IGNORECASE)


class ToolRedlineGuardTests(unittest.TestCase):
    def test_registry_has_no_payment_install_or_credential_tools(self):
        names = sorted(REGISTRY_TOOL_HANDLERS)
        violations = [name for name in names if FORBIDDEN.match(name)]
        self.assertEqual(
            violations,
            [],
            f"红线工具不得注册：{violations}。钱/装/身份三类动作永久不开放。",
        )

    def test_every_registered_tool_name_is_a_stable_snake_case_identifier(self):
        for name in REGISTRY_TOOL_HANDLERS:
            self.assertRegex(name, r"^[a-z][a-z0-9_]*$", name)
```

补充要求：

1. 若注册表未来支持插件式 `register_tool_def`（`registry_tools.py:1256-1280`），测试必须同时覆盖插件注册结果；可在 `register_tool_def` 内增加同名规则校验，注册即拒绝。
2. 测试只断言“名字”，不替代风险分级；B1-05 的 L2 定级仍需 `ToolDefinition.risk` 断言或配置测试覆盖。
3. 该测试不得因缺少 `DATABASE_URL`/`psycopg` 被跳过：`registry_tools` 的数据库依赖是惰性导入（`registry_tools.py:21-32`），可在纯标准库环境导入。
4. 测试加入后必须进入 ruff 门禁；当前 ruff 采用 include 白名单，新增测试要显式加入，或按 C2 结论改为全量 tracked `.py`（推荐）。

### 2.3 运行期第二道守护（建议后端在 B1-05 一并落地）

仅靠测试是“事后发现”。建议在 `SupervisedToolGateway.__init__` 或可信组装层增加启动期校验：

- 工具名命中红线前缀 → `ValueError`，服务拒绝启动；
- 从注册表读取并构建 `ToolDefinition` 时同样校验；
- 校验失败必须写安全审计（如果审计可用），否则至少输出明确错误并 fail-closed。

这不改变 L3 语义，只增加“名字黑名单”这一条与风险等级正交的守护。

## 3. 与 B1-04 的接口

- B1-04 的审批创建只对 L2 生效；B1-05 的四个工具定级后自然进入审批闭环。
- 网关消费审批的条件仍是 `definition.risk == RiskLevel.EXTERNAL_OR_IRREVERSIBLE`（`gateway.py:313`），与本轮定级一致。
- L3 工具即使被错误授予 `approval_id`，也不会走 `ApprovalVerifier.consume`；仍按 `policy.py:74-78` 拒绝。

## 4. 验收标准

1. `REGISTRY_TOOL_HANDLERS` 中不存在匹配 `^(payment|install|credential)([._-]|$)` 的工具名。
2. 四个工具的风险等级为 L2，且有测试断言（建议参数化）。
3. L3 行为回归测试与改造前一致：无审批、直接拒绝。
4. 新增测试可在无数据库、无可选依赖环境执行通过。
5. 若 `registry_update_agent` 未在本轮处理，必须在 B1-05 交付说明中列为已知风险，不得声称“身份类工具已全部收敛”。

## 5. 证据

- 风险等级定义：`agent_platform/approval/policy.py:16-20`
- L3 拒绝逻辑：`agent_platform/approval/policy.py:74-78`
- L2 审批校验：`agent_platform/approval/policy.py:80-88`
- 网关消费条件：`agent_platform/tools/gateway.py:312-339`
- 四个工具定义：`agent_platform/tools/registry_tools.py:1130-1180`、`1210-1247`
- 插件注册入口：`agent_platform/tools/registry_tools.py:1256-1280`
