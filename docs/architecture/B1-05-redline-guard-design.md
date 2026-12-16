# B1-05 红线守护设计（财务/身份工具 L2 + 三层守护）

> 状态：架构师设计签字（含 2026-12-15 产品经理加严 addendum）
> 日期：2026-12-15
> 范围：只做风险定级与守护测试设计，不改变 `agent_platform/approval/policy.py` 与 `agent_platform/tools/gateway.py` 的 L3 语义。
> 关联：[B1-04 审批闭环设计签字](B1-04-approval-closed-loop-signoff.md)、[C2 ruff 口径](../quality/C2-ruff-gate-conclusion.md)

## 0. 结论（加严后）

1. 覆盖工具由四个改为**五个**：`ledger_create`、`ledger_add_entry`、`registry_create_agent`、`agent_factory`、`registry_update_agent` 全部定 **L2（`RiskLevel.EXTERNAL_OR_IRREVERSIBLE`）**，执行必须走 B1-04 审批闭环。
2. `registry_update_agent` 可修改 `tool_ids`，等价于给已有身份扩权，**这正是升 L2 的理由**；不得再保留在 `INTERNAL_REVERSIBLE`。
3. 红线守护从“静态一条”改为**三层全必过**：
   - ① `register_tool_def` 内置前缀拦截，命中 `payment.`/`install.`/`credential.` 直接 `raise`；
   - ② `auto_discover_trusted_handlers()` 之后对 `REGISTRY_TOOL_HANDLERS` 做静态断言；
   - ③ `build_tool_definitions` 对 `trusted` 与 `registry` 的 risk 取 `max`，registry 不得降档；用假 `RegistryVersion` 做纯内存测试。
4. 真 PG 集成测试可 skip；以上①～③三层**不得 skip**。
5. B1-04 设计签字继续有效；其 approve 用例必须注入幂等存储（`ToolEffectStore` 或内存实现）+ `run_id` + `call_id`，否则 L2 审批通过后仍会在网关幂等前置检查处失败。

## 1. 加严后的定级对象与依据

当前工具注册表位于 `agent_platform/tools/registry_tools.py:1120-1247`。

| 工具 | 当前行 | 加严前 | 加严后 | 理由 |
|---|---|---|---|---|
| `registry_create_agent` | `registry_tools.py:1130-1138` | `INTERNAL_REVERSIBLE` | **L2** | 新建 Agent 身份并发布版本 |
| `registry_update_agent` | `registry_tools.py:1139-1147` | `INTERNAL_REVERSIBLE` | **L2** | 可修改 `tool_ids`，给已有身份扩权，属身份提权入口 |
| `ledger_create` | `registry_tools.py:1163-1171` | `INTERNAL_REVERSIBLE` | **L2** | 创建租户财务账本，属“钱”的持久对象 |
| `ledger_add_entry` | `registry_tools.py:1172-1180` | `INTERNAL_REVERSIBLE` | **L2** | 写入收入/支出流水并改变余额，属不可逆资金事实 |
| `agent_factory` | `registry_tools.py:1210-1247` | `INTERNAL_REVERSIBLE` | **L2** | 一站式创建/更新 Agent 身份，可赋予任意工具（含财务工具） |

定级规则（后续新工具沿用）：

> 只要工具会创建/修改租户资金事实、创建/修改 Agent 身份，或修改身份可授予的权限集合（含 `tool_ids`），就必须至少为 L2；命中“钱、装、身份”三类永久红线之一的工具不得注册为 L0/L1。

L3 不受影响：L3 工具仍由授权人直接执行，网关不会为其创建审批（`approval/policy.py:74-78`）。

### 1.1 其余工具复核结论

| 工具 | 当前风险 | 结论 |
|---|---|---|
| `task_dispatch` | `INTERNAL_REVERSIBLE`（`registry_tools.py:1148-1162`） | 保持 L1；会创建子任务/子 Run 并消耗预算，纳入 D-04 的预算/深度限制，不属于五个 L2 身份/财务工具 |
| `ledger_query` / `ledger_report` | `READ_ONLY` | 保持 L0 |
| `registry_list_agents` / `registry_list_tools` | `READ_ONLY` | 保持 L0 |

五个 L2 工具之外不得再以“本轮只改了五个”为由忽略同规则的新工具；新工具按第 1 节规则定级，并由第 2 节三层守护兜底。

## 2. 三层红线守护（全必过）

### 2.1 第一层：`register_tool_def` 内置前缀拦截

现状：`register_tool_def`（`registry_tools.py:1256-1293`）只校验空名与核心名冲突，不校验红线前缀；插件可在 import 时注册任意名字。

契约：

```python
FORBIDDEN_TOOL_PREFIX = re.compile(r"^(payment|install|credential)([._-]|$)", re.IGNORECASE)

def register_tool_def(tool_def: ToolDefinition) -> None:
    if FORBIDDEN_TOOL_PREFIX.match(tool_def.name):
        raise ValueError(
            f"tool {tool_def.name!r} is forbidden: payment/install/credential "
            "are permanently closed red lines"
        )
    ...
```

要求：

- 校验必须在任何写入 `REGISTRY_TOOL_HANDLERS` 之前执行。
- 插件、动态 MCP 适配器、`handlers/` 子包模块，全部走同一入口，不得绕过。
- 命中即 `raise ValueError`，不允许降级为 warning 或静默忽略。
- `auto_discover_trusted_handlers()`（`registry_tools.py:1301-1320`）在模块加载时自动执行（`1323-1326`），因此第一层能在 import 阶段就拦住红线工具；导入异常必须向上传播，不得吞掉。

### 2.2 第二层：`auto_discover_trusted_handlers()` 之后的静态断言

现状：注册表是模块级可变字典 `REGISTRY_TOOL_HANDLERS`（`registry_tools.py:1120`），插件发现后可能新增条目。

契约（测试落点：`tests/test_tool_redline_guard.py`）：

```python
from agent_platform.tools.registry_tools import (
    REGISTRY_TOOL_HANDLERS,
    auto_discover_trusted_handlers,
)

FORBIDDEN = re.compile(r"^(payment|install|credential)([._-]|$)", re.IGNORECASE)

def test_no_forbidden_tools_after_discovery():
    auto_discover_trusted_handlers()
    violations = [name for name in REGISTRY_TOOL_HANDLERS if FORBIDDEN.match(name)]
    assert violations == [], f"红线工具不得注册：{violations}"
```

要求：

- 必须先调用 `auto_discover_trusted_handlers()`，再断言；不能只查 import 时的快照。
- 断言对象是最终 `REGISTRY_TOOL_HANDLERS`，不是源码文本，也不是某个局部列表。
- 同时断言五个 L2 工具的风险等级：

```python
EXPECTED_L2 = {
    "ledger_create",
    "ledger_add_entry",
    "registry_create_agent",
    "registry_update_agent",
    "agent_factory",
}

def test_finance_identity_tools_are_l2():
    auto_discover_trusted_handlers()
    for name in EXPECTED_L2:
        assert REGISTRY_TOOL_HANDLERS[name].risk == RiskLevel.EXTERNAL_OR_IRREVERSIBLE
```

- 该层不依赖 PostgreSQL、不依赖网络；不得 skip。

### 2.3 第三层：`build_tool_definitions` 取 max，registry 不得降档

现状：`agent_platform/tools/registry_catalog.py:23-74` 从 registry 读取 `risk_level`，并在 `69-73` 直接用 `replace(..., risk=risk, ...)` 覆盖 trusted 定义。结果是 registry 可以把一个本应 L2 的工具降成 L0/L1，形成“注册表降档”漏洞。

契约：

```python
registry_risk = _RISK_LEVELS[risk_name]
effective_risk = max(trusted.risk, registry_risk)
...
replace(trusted, name=item.item_id, risk=effective_risk, ...)
```

要求：

- `max` 使用 `RiskLevel` 的 `IntEnum` 顺序：L0 < L1 < L2 < L3。
- registry 只能升档或持平，**不得降档**。
- registry 的 `risk_level` 缺失/非法仍按现状抛 `RegistryError`（`registry_catalog.py:49-52`）。
- trusted 必须是服务端可信定义；registry 是配置，不得低于 trusted。
- 现有 `tests/test_tool_registry_catalog.py:33-50` 只验证 registry 值被加载，未覆盖降档；需补纯内存用例。

纯内存测试（假 `RegistryVersion`，不连 PG）：

```python
from agent_platform.control_plane.registry import RegistryVersion
from agent_platform.tools.registry_catalog import build_tool_definitions

def _registry_tool(risk_level: str) -> RegistryVersion:
    return RegistryVersion(
        tenant_id="t", kind="tool", item_id="demo", version=1,
        definition={
            "risk_level": risk_level,
            "description": "demo",
            "allowed_roles": ["agent"],
            "input_schema": {"type": "object"},
        },
        status="published", created_by="admin",
        created_at=datetime.now(timezone.utc),
    )

def test_registry_cannot_downgrade_trusted_risk():
    trusted = ToolDefinition(
        name="demo",
        risk=RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
        handler=async_noop,
        resource_resolver=lambda args: "demo:1",
        resource_authorizer=async_true,
    )
    built = build_tool_definitions(
        published_tools=(_registry_tool("read_only"),),
        trusted_handlers={"demo": trusted},
    )
    assert built[0].risk == RiskLevel.EXTERNAL_OR_IRREVERSIBLE
```

必须覆盖的用例：

| trusted | registry | 期望 effective |
|---|---|---|
| L2 | L0 | L2 |
| L1 | L2 | L2 |
| L2 | L3 | L3 |
| L2 | L2 | L2 |

依赖说明：`build_tool_definitions` 会导入 `jsonschema` 校验 schema（`registry_catalog.py:59-65`），该依赖已列入 `requirements-platform.txt:9`。因此第三层测试**不能因本地缺 jsonschema 而 skip**；应在安装平台依赖的 CI 中执行，本地缺依赖时如实标注“未执行”，不得写成“通过”。

### 2.4 三层与 PG 集成的边界

| 层 | 是否允许 skip | 说明 |
|---|---|---|
| ① `register_tool_def` 前缀拦截 | **否** | 纯内存，import 即可测 |
| ② discovery 后静态断言 | **否** | 纯内存，不连 PG |
| ③ `build_tool_definitions` 取 max | **否** | 假 `RegistryVersion`，不连 PG；需 jsonschema |
| 真 PostgreSQL 集成 | 可 skip | 仅验证持久化/权限等现场能力，不作为红线守护的替代 |

测试文件建议：`tests/test_tool_redline_guard.py`。三层用例放在同一文件；PG 集成用例单独文件或明确 `skipUnless`，不得把三层包进同一个 skip。

## 3. 与 B1-04 的接口（签字补充）

B1-04 设计签字继续有效。其 L2 approve 用例必须满足：

1. 注入幂等存储：`ToolEffectStore` 或内存实现；不能传 `None`。
2. 提供非空 `run_id`。
3. 提供非空 `call_id`。

原因：网关对 L2 的幂等前置检查要求 `idempotency_store + run_id + call_id`，缺失会直接 `ToolExecutionDenied`（`agent_platform/tools/gateway.py:282-310`）。测试若只传 `approval_id`，会在到达审批消费（`gateway.py:312-339`）之前失败，形成“审批已通过但工具无法执行”的假阴性。

补充到 B1-04 验收用例：

```python
await gateway.call(
    tenant_id="t", actor_id="u", actor_roles=("agent",),
    tool_name="ledger_add_entry", resource="ledger:main",
    arguments={"amount": "1.00", ...},
    approval_id=approval.approval_id,
    run_id=run_id,          # 必填
    call_id=call_id,        # 必填
)
# 网关构造时必须注入 idempotency_store=ToolEffectStore(...) 或内存实现
```

L3 语义不变：即使传入上述参数，L3 仍按 `approval/policy.py:74-78` 拒绝，不进审批闭环。

## 4. 验收标准

1. `REGISTRY_TOOL_HANDLERS` 中不存在匹配 `^(payment|install|credential)([._-]|$)` 的工具名。
2. `register_tool_def` 对命中前缀的名字直接 `raise ValueError`，且不写入注册表。
3. `auto_discover_trusted_handlers()` 之后，静态断言最终注册表无红线工具。
4. 五个工具的风险等级为 L2，并有断言。
5. `build_tool_definitions` 对任意 trusted/registry 组合取 max；registry 不能降档。
6. 三层测试均不 skip；真 PG 集成可 skip。
7. B1-04 的 approve 用例注入幂等存储 + `run_id` + `call_id`，能实际走到审批消费与工具执行。
8. L3 回归测试与改造前一致：无审批、直接拒绝。

## 5. 证据

- 风险等级定义：`agent_platform/approval/policy.py:16-20`
- L3 拒绝逻辑：`agent_platform/approval/policy.py:74-78`
- L2 审批校验：`agent_platform/approval/policy.py:80-88`
- 网关幂等前置：`agent_platform/tools/gateway.py:282-310`
- 网关消费条件：`agent_platform/tools/gateway.py:312-339`
- 五个工具定义：`agent_platform/tools/registry_tools.py:1130-1180`、`1210-1247`
- 插件注册入口：`agent_platform/tools/registry_tools.py:1256-1293`
- 自动发现：`agent_platform/tools/registry_tools.py:1301-1320`、`1323-1326`
- registry 风险覆盖现状：`agent_platform/tools/registry_catalog.py:49-73`
- 现有 registry 测试：`tests/test_tool_registry_catalog.py:33-79`
