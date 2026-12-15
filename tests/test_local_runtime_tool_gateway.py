"""B1-03: local Run tool calls must go through SupervisedToolGateway.

The source-level test runs everywhere. The behavioural tests import
``deploy.local_runtime`` (needs langgraph/psycopg/fastapi) and the durable audit
plus idempotency assertions need ``AGENT_PLATFORM_TEST_DSN``.
"""
from __future__ import annotations

import ast
import os
import unittest
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

SOURCE = Path(__file__).resolve().parents[1] / "deploy" / "local_runtime.py"

try:  # pragma: no cover - dependency guard
    from agent_platform.approval.policy import RiskLevel
    from agent_platform.tools.idempotency import InMemoryToolEffectStore
    from deploy import local_runtime
    _DEPS_ERROR: Exception | None = None
except Exception as exc:  # pragma: no cover - dependency guard
    local_runtime = None  # type: ignore[assignment]
    RiskLevel = None  # type: ignore[assignment]
    InMemoryToolEffectStore = None  # type: ignore[assignment]
    _DEPS_ERROR = exc

DSN = os.environ.get("AGENT_PLATFORM_TEST_DSN")


class _Audit:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    async def record(self, **kwargs: Any) -> None:
        self.records.append(dict(kwargs))


class _Approvals:
    def __init__(self, *, allowed: bool = True) -> None:
        self.allowed = allowed
        self.consumed: list[dict[str, Any]] = []

    async def consume(self, **kwargs: Any) -> bool:
        self.consumed.append(dict(kwargs))
        return self.allowed


def _handler(calls: list[dict[str, Any]], result: Any = None):
    async def handler(arguments: Mapping[str, Any]) -> Any:
        calls.append(dict(arguments))
        return {"ok": True} if result is None else result
    return handler


def _definition(name: str, risk: Any, handler: Any, *, roles: tuple[str, ...] = ("*",)):
    from agent_platform.tools.gateway import ToolDefinition

    async def _authorize(_context: Any, _arguments: Mapping[str, Any]) -> bool:
        return True

    return ToolDefinition(
        name=name,
        risk=risk,
        handler=handler,
        allowed_roles=roles,
        resource_resolver=lambda args: f"resource:{args.get('target', 'global')}",
        resource_authorizer=_authorize,
    )


def _dummy_connection_factory():
    raise AssertionError("connection factory must not be used when fakes are injected")


class LocalRuntimeGatewayWiringSourceTests(unittest.TestCase):
    """架构约束：assistant 节点不得直连 handler，只能经过 Gateway。"""

    def setUp(self) -> None:
        self.source = SOURCE.read_text(encoding="utf-8")
        self.tree = ast.parse(self.source)

    def _call_owners(self, attribute: str) -> set[str]:
        owners: set[str] = set()

        class Visitor(ast.NodeVisitor):
            def __init__(self) -> None:
                self.stack: list[str] = []

            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                self.stack.append(node.name)
                self.generic_visit(node)
                self.stack.pop()

            visit_AsyncFunctionDef = visit_FunctionDef

            def visit_Call(self, node: ast.Call) -> None:
                func = node.func
                matched = (
                    isinstance(func, ast.Attribute) and func.attr == attribute
                ) or (
                    isinstance(func, ast.Name) and func.id == attribute
                )
                if matched:
                    owners.add(self.stack[-1] if self.stack else "<module>")
                self.generic_visit(node)

        Visitor().visit(self.tree)
        return owners

    def test_handler_is_only_invoked_by_the_gateway_context_bridge(self):
        # 唯一直接调用 handler 的位置是绑定给 Gateway 的 contextual_handler。
        self.assertEqual(self._call_owners("handler"), {"_invoke"})
        # Gateway 调用只出现在 _call_tool，assistant 节点只经过 _call_tool。
        self.assertEqual(self._call_owners("call_resolved"), {"_call_tool"})
        self.assertIn("assistant", self._call_owners("_call_tool"))
        self.assertNotIn("_run_tool_handler", self.source)
        self.assertNotIn("REGISTRY_TOOL_HANDLERS.get", self.source)

    def test_global_handler_map_is_only_used_to_build_gateway_definitions(self):
        tree = self.tree
        allowed = {"_registry_tool_handlers", "_tool_gateway"}
        owners: set[str] = set()

        class Visitor(ast.NodeVisitor):
            def __init__(self) -> None:
                self.stack: list[str] = []

            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                self.stack.append(node.name)
                self.generic_visit(node)
                self.stack.pop()

            visit_AsyncFunctionDef = visit_FunctionDef

            def visit_Name(self, node: ast.Name) -> None:
                if node.id == "REGISTRY_TOOL_HANDLERS":
                    owners.add(self.stack[-1] if self.stack else "<module>")
                self.generic_visit(node)

        Visitor().visit(tree)
        self.assertEqual(owners - allowed, set())


@unittest.skipUnless(_DEPS_ERROR is None, f"local runtime dependencies missing: {_DEPS_ERROR}")
class LocalRuntimeGatewayBehaviourTests(unittest.IsolatedAsyncioTestCase):
    def _gateway(self, *, definitions, allowed, audit, approvals=None,
                 idempotency_store=None, session_id=None):
        return local_runtime._tool_gateway(
            connection_factory=_dummy_connection_factory,
            allowed_tool_names=allowed,
            session_id=session_id,
            tool_definitions=definitions,
            approval_verifier=approvals or _Approvals(),
            audit_sink=audit,
            idempotency_store=idempotency_store or InMemoryToolEffectStore(),
        )

    async def _call(self, gateway, tool_name: str, *, call_id: str = "call-1",
                    arguments: Mapping[str, Any] | None = None):
        return await local_runtime._call_tool(
            gateway,
            tool_name=tool_name,
            arguments=arguments or {},
            tenant_id="tenant-a",
            actor_id="actor-1",
            actor_roles=local_runtime.RUN_TOOL_ACTOR_ROLES,
            run_id="run-1",
            agent_id="agent-1",
            call_id=call_id,
        )

    async def test_tool_outside_the_run_allowlist_is_rejected(self):
        calls: list[dict[str, Any]] = []
        definitions = {
            "ledger_query": _definition("ledger_query", RiskLevel.READ_ONLY, _handler(calls)),
            "task_dispatch": _definition("task_dispatch", RiskLevel.INTERNAL_REVERSIBLE, _handler(calls)),
        }
        audit = _Audit()
        gateway = self._gateway(
            definitions=definitions, allowed=["ledger_query"], audit=audit,
        )
        result = await self._call(gateway, "task_dispatch")
        self.assertIn("rejected", result["error"])
        self.assertEqual(calls, [])

    async def test_role_restricted_tool_is_denied_and_audited(self):
        calls: list[dict[str, Any]] = []
        definitions = {
            "admin_only": _definition(
                "admin_only", RiskLevel.INTERNAL_REVERSIBLE, _handler(calls),
                roles=("admin",),
            ),
        }
        audit = _Audit()
        gateway = self._gateway(definitions=definitions, allowed=["admin_only"], audit=audit)
        result = await self._call(gateway, "admin_only")
        self.assertIn("not allowed", result["error"])
        self.assertEqual(calls, [])
        self.assertEqual(audit.records, [])

    async def test_l2_tool_without_approval_is_denied(self):
        calls: list[dict[str, Any]] = []
        definitions = {
            "send_message": _definition(
                "send_message", RiskLevel.EXTERNAL_OR_IRREVERSIBLE, _handler(calls),
            ),
        }
        audit = _Audit()
        approvals = _Approvals()
        gateway = self._gateway(
            definitions=definitions, allowed=["send_message"], audit=audit,
            approvals=approvals,
        )
        result = await self._call(gateway, "send_message")
        self.assertIn("approval", result["error"])
        self.assertEqual(calls, [])
        self.assertEqual(approvals.consumed, [])
        self.assertEqual(audit.records[-1]["outcome"], "denied")
        self.assertIn("approval", audit.records[-1]["detail"])

    async def test_l1_call_writes_started_and_succeeded_audit(self):
        calls: list[dict[str, Any]] = []
        definitions = {
            "ledger_query": _definition("ledger_query", RiskLevel.READ_ONLY, _handler(calls)),
        }
        audit = _Audit()
        gateway = self._gateway(definitions=definitions, allowed=["ledger_query"], audit=audit)
        result = await self._call(gateway, "ledger_query")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            [(row["outcome"], row["action"]) for row in audit.records],
            [("started", "ledger_query"), ("succeeded", "ledger_query")],
        )
        for row in audit.records:
            self.assertEqual(row["tenant_id"], "tenant-a")
            self.assertEqual(row["run_id"], "run-1")
            self.assertEqual(row["agent_id"], "agent-1")

    async def test_trusted_run_identity_is_injected_into_handler_arguments(self):
        calls: list[dict[str, Any]] = []
        definitions = {
            "ledger_query": _definition("ledger_query", RiskLevel.READ_ONLY, _handler(calls)),
        }
        gateway = self._gateway(
            definitions=definitions, allowed=["ledger_query"],
            audit=_Audit(), session_id="session-9",
        )
        await self._call(gateway, "ledger_query", arguments={"limit": 5})
        self.assertEqual(calls[0]["limit"], 5)
        self.assertEqual(calls[0]["_tenant_id"], "tenant-a")
        self.assertEqual(calls[0]["_run_id"], "run-1")
        self.assertEqual(calls[0]["_agent_id"], "agent-1")
        self.assertEqual(calls[0]["_session_id"], "session-9")

    async def test_idempotent_replay_does_not_dispatch_twice(self):
        calls: list[dict[str, Any]] = []
        definitions = {
            "send_message": _definition(
                "send_message", RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
                _handler(calls, result={"provider_receipt": "r-1"}),
            ),
        }
        audit = _Audit()
        gateway = self._gateway(
            definitions=definitions, allowed=["send_message"], audit=audit,
            approvals=_Approvals(),
        )
        first = await gateway.call_resolved(
            tenant_id="tenant-a", actor_id="actor-1",
            actor_roles=local_runtime.RUN_TOOL_ACTOR_ROLES,
            tool_name="send_message", arguments={"target": "customer-1"},
            approval_id="approval-1", run_id="run-1", agent_id="agent-1",
            call_id="call-stable",
        )
        second = await gateway.call_resolved(
            tenant_id="tenant-a", actor_id="actor-1",
            actor_roles=local_runtime.RUN_TOOL_ACTOR_ROLES,
            tool_name="send_message", arguments={"target": "customer-1"},
            approval_id="approval-1", run_id="run-1", agent_id="agent-1",
            call_id="call-stable",
        )
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)
        self.assertIn("replayed", [row["outcome"] for row in audit.records])


@unittest.skipUnless(DSN, "AGENT_PLATFORM_TEST_DSN is not configured")
@unittest.skipUnless(_DEPS_ERROR is None, f"local runtime dependencies missing: {_DEPS_ERROR}")
class LocalRuntimeGatewayDurableBoundaryTests(unittest.IsolatedAsyncioTestCase):
    """真实 PostgreSQL：审计落库 + 工具副作用幂等重放。"""

    async def asyncSetUp(self) -> None:
        import psycopg
        from psycopg.rows import dict_row

        self.tenant_id = f"gateway-test-{uuid4().hex[:12]}"
        self.run_id = str(uuid4())
        self.agent_id = "gateway-agent"
        self._connect = psycopg.AsyncConnection.connect
        self._dict_row = dict_row
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            await conn.execute(
                "INSERT INTO platform_tenants (tenant_id, display_name) VALUES (%s, %s)",
                (self.tenant_id, "gateway test tenant"),
            )
            await conn.execute(
                """INSERT INTO platform_agents
                   (tenant_id, agent_id, display_name, role_definition)
                   VALUES (%s, %s, %s, %s)""",
                (self.tenant_id, self.agent_id, "Gateway Agent", "test"),
            )
            await conn.execute(
                """INSERT INTO platform_runs
                   (tenant_id, run_id, agent_id, template_id, template_version, status)
                   VALUES (%s, %s::uuid, %s, 'local-template', 1, 'running')""",
                (self.tenant_id, self.run_id, self.agent_id),
            )
            await conn.commit()

    async def asyncTearDown(self) -> None:
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            # platform_tool_audit 是 append-only（触发器禁止删除），保留审计行。
            await conn.execute(
                "DELETE FROM platform_tool_effects WHERE tenant_id=%s", (self.tenant_id,),
            )
            await conn.execute(
                "DELETE FROM platform_runs WHERE tenant_id=%s", (self.tenant_id,),
            )
            await conn.execute(
                "DELETE FROM platform_agents WHERE tenant_id=%s", (self.tenant_id,),
            )
            # 审计行 append-only 且引用租户，保留唯一测试租户（tenant_id 每次随机）。
            await conn.commit()

    async def test_audit_lands_in_platform_tool_audit_and_replay_is_cached(self):
        from agent_platform.approval.postgres import PostgresAuditSink
        from agent_platform.tools.idempotency import PostgresToolEffectStore

        calls: list[dict[str, Any]] = []
        definitions = {
            "send_message": _definition(
                "send_message", RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
                _handler(calls, result={"provider_receipt": "receipt-9"}),
            ),
        }

        async def connection_factory():
            return await self._connect(DSN, row_factory=self._dict_row)

        gateway = local_runtime._tool_gateway(
            connection_factory=connection_factory,
            allowed_tool_names=["send_message"],
            tool_definitions=definitions,
            approval_verifier=_Approvals(),
            audit_sink=PostgresAuditSink(connection_factory),
            idempotency_store=PostgresToolEffectStore(connection_factory),
        )
        request = dict(
            tenant_id=self.tenant_id, actor_id="actor-1",
            actor_roles=local_runtime.RUN_TOOL_ACTOR_ROLES,
            tool_name="send_message", arguments={"target": "customer-1"},
            approval_id="approval-1", run_id=self.run_id, agent_id=self.agent_id,
            call_id="call-durable",
        )
        first = await gateway.call_resolved(**request)
        second = await gateway.call_resolved(**request)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)

        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            cur = await conn.execute(
                "SELECT action, outcome, detail FROM platform_tool_audit "
                "WHERE tenant_id=%s ORDER BY audit_id",
                (self.tenant_id,),
            )
            rows = [dict(row) for row in await cur.fetchall()]
        outcomes = [row["outcome"] for row in rows]
        self.assertEqual(outcomes, ["started", "succeeded", "succeeded"])
        self.assertIn("event=replayed", rows[-1]["detail"])
        self.assertTrue(all(row["action"] == "send_message" for row in rows))


if __name__ == "__main__":
    unittest.main()
