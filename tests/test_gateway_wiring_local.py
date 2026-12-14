"""Gateway wiring tests for the deployment Run graph.

These tests exercise the real ``SupervisedToolGateway`` policy/audit path that
``deploy/local_runtime.py`` now uses for every model-requested tool call, with
PostgreSQL ports replaced by in-memory fakes (psycopg is not needed here).
"""
from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any, Mapping

from agent_platform.approval.policy import RiskLevel
from agent_platform.tools.gateway import ToolDefinition
from agent_platform.tools.idempotency import InMemoryToolEffectStore
from deploy.local_tool_gateway import (
    build_run_tool_gateway,
    invoke_tool,
    tool_schemas_for_llm,
)

TENANT = "tenant-a"
RUN_ID = "11111111-1111-1111-1111-111111111111"
ACTOR = "22222222-2222-2222-2222-222222222222"


class RecordingAuditSink:
    """Audit sink fake with the exact ``AuditSink`` protocol signature."""

    def __init__(self, *, fail_on: str | None = None) -> None:
        self.fail_on = fail_on
        self.attempts: list[dict[str, Any]] = []
        self.records: list[dict[str, Any]] = []

    async def record(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        action: str,
        resource: str,
        action_digest: str,
        outcome: str,
        run_id: str | None = None,
        agent_id: str | None = None,
        detail: str = "",
    ) -> None:
        entry = {
            "tenant_id": tenant_id,
            "actor_id": actor_id,
            "action": action,
            "resource": resource,
            "action_digest": action_digest,
            "outcome": outcome,
            "run_id": run_id,
            "agent_id": agent_id,
            "detail": detail,
        }
        self.attempts.append(entry)
        if self.fail_on is not None and outcome == self.fail_on:
            raise RuntimeError("audit store unavailable")
        self.records.append(entry)


class FakeApprovalVerifier:
    """Approval verifier fake matching ``ApprovalVerifier.consume`` exactly."""

    def __init__(self, *, valid: bool) -> None:
        self.valid = valid
        self.calls: list[dict[str, Any]] = []

    async def consume(
        self,
        *,
        tenant_id: str,
        approval_id: str,
        action_digest: str,
        policy_version: str = "1",
        run_id: str | None = None,
    ) -> bool:
        self.calls.append({
            "tenant_id": tenant_id,
            "approval_id": approval_id,
            "action_digest": action_digest,
            "policy_version": policy_version,
            "run_id": run_id,
        })
        return self.valid


class RecordingHandler:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.calls: list[Mapping[str, Any]] = []

    async def __call__(self, arguments: Mapping[str, Any]) -> Any:
        self.calls.append(dict(arguments))
        return self.result


async def allow_resource(_context: Any, _arguments: Mapping[str, Any]) -> bool:
    return True


def make_tool(name: str, risk: RiskLevel, handler: Any) -> ToolDefinition:
    return ToolDefinition(
        name=name,
        risk=risk,
        handler=handler,
        description=f"test tool {name}",
        resource_resolver=lambda _arguments: f"resource:{name}",
        resource_authorizer=allow_resource,
    )


def build_gateway(
    tools: tuple[ToolDefinition, ...], *,
    audit_sink: RecordingAuditSink,
    approval: FakeApprovalVerifier | None = None,
    effects: InMemoryToolEffectStore | None = None,
):
    async def connection_factory() -> Any:  # pragma: no cover - must not be used
        raise AssertionError("tests must inject in-memory ports")

    return build_run_tool_gateway(
        tools=tools,
        connection_factory=connection_factory,
        session_id="session-1",
        approval_verifier=approval or FakeApprovalVerifier(valid=False),
        audit_sink=audit_sink,
        idempotency_store=effects or InMemoryToolEffectStore(),
    )


class GatewayWiringTests(unittest.IsolatedAsyncioTestCase):
    async def test_high_risk_tool_without_approval_is_denied_and_audited(self):
        handler = RecordingHandler({"transferred": True})
        sink = RecordingAuditSink()
        gateway = build_gateway(
            (make_tool("wire_transfer", RiskLevel.EXTERNAL_OR_IRREVERSIBLE, handler),),
            audit_sink=sink,
        )

        result = await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=("member",),
            run_id=RUN_ID,
            agent_id="finance",
            tool_name="wire_transfer",
            arguments={"amount": 100},
            call_id="call-1",
        )

        self.assertTrue(result.get("denied"))
        self.assertEqual(handler.calls, [])
        denied = [row for row in sink.records if row["outcome"] == "denied"]
        self.assertEqual(len(denied), 1)
        self.assertEqual(denied[0]["tenant_id"], TENANT)
        self.assertEqual(denied[0]["actor_id"], ACTOR)
        self.assertEqual(denied[0]["run_id"], RUN_ID)
        self.assertEqual(denied[0]["agent_id"], "finance")
        self.assertIn("approval", denied[0]["detail"])

    async def test_audit_failure_prevents_execution(self):
        handler = RecordingHandler({"ok": True})
        sink = RecordingAuditSink(fail_on="started")
        gateway = build_gateway(
            (make_tool("list_items", RiskLevel.READ_ONLY, handler),),
            audit_sink=sink,
        )

        result = await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=("member",),
            run_id=RUN_ID,
            agent_id="ops",
            tool_name="list_items",
            arguments={},
            call_id="call-2",
        )

        self.assertTrue(result.get("failed"))
        self.assertEqual(handler.calls, [])
        self.assertEqual([row["outcome"] for row in sink.records], [])
        self.assertEqual([row["outcome"] for row in sink.attempts], ["started"])

    async def test_approved_high_risk_tool_executes_once_per_call_id(self):
        handler = RecordingHandler({"transferred": True})
        sink = RecordingAuditSink()
        approval = FakeApprovalVerifier(valid=True)
        gateway = build_gateway(
            (make_tool("wire_transfer", RiskLevel.EXTERNAL_OR_IRREVERSIBLE, handler),),
            audit_sink=sink,
            approval=approval,
            effects=InMemoryToolEffectStore(),
        )
        kwargs = dict(
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=("member",),
            run_id=RUN_ID,
            agent_id="finance",
            tool_name="wire_transfer",
            arguments={"amount": 100},
            call_id="call-3",
            approval_id="33333333-3333-3333-3333-333333333333",
        )

        first = await invoke_tool(gateway, **kwargs)
        second = await invoke_tool(gateway, **kwargs)

        self.assertEqual(first, {"transferred": True})
        self.assertEqual(second, {"transferred": True})
        self.assertEqual(len(handler.calls), 1)
        self.assertEqual(len(approval.calls), 1)
        self.assertIn("replayed", [row["outcome"] for row in sink.records])

    async def test_handler_receives_trusted_run_context(self):
        handler = RecordingHandler({"ok": True})
        sink = RecordingAuditSink()
        gateway = build_gateway(
            (make_tool("list_items", RiskLevel.READ_ONLY, handler),),
            audit_sink=sink,
        )

        await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=("member",),
            run_id=RUN_ID,
            agent_id="ops",
            tool_name="list_items",
            arguments={"filter": "open"},
            call_id="call-4",
        )

        self.assertEqual(len(handler.calls), 1)
        received = handler.calls[0]
        self.assertEqual(received["filter"], "open")
        self.assertEqual(received["_tenant_id"], TENANT)
        self.assertEqual(received["_run_id"], RUN_ID)
        self.assertEqual(received["_agent_id"], "ops")
        self.assertEqual(received["_session_id"], "session-1")
        succeeded = [row for row in sink.records if row["outcome"] == "succeeded"]
        self.assertEqual(len(succeeded), 1)

    async def test_missing_run_actor_is_denied_without_execution(self):
        handler = RecordingHandler({"ok": True})
        sink = RecordingAuditSink()
        gateway = build_gateway(
            (make_tool("list_items", RiskLevel.READ_ONLY, handler),),
            audit_sink=sink,
        )

        result = await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id="",
            actor_roles=(),
            run_id=RUN_ID,
            agent_id="ops",
            tool_name="list_items",
            arguments={},
            call_id="call-5",
        )

        self.assertTrue(result.get("denied"))
        self.assertEqual(handler.calls, [])
        self.assertEqual(sink.records, [])

    async def test_unregistered_tool_is_denied(self):
        handler = RecordingHandler({"ok": True})
        sink = RecordingAuditSink()
        gateway = build_gateway(
            (make_tool("list_items", RiskLevel.READ_ONLY, handler),),
            audit_sink=sink,
        )

        result = await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=("member",),
            run_id=RUN_ID,
            agent_id="ops",
            tool_name="not_registered",
            arguments={},
            call_id="call-6",
        )

        self.assertTrue(result.get("denied"))
        self.assertEqual(handler.calls, [])

    async def test_declared_tool_roles_are_enforced(self):
        handler = RecordingHandler({"ok": True})
        sink = RecordingAuditSink()
        tool = ToolDefinition(
            name="admin_only",
            risk=RiskLevel.READ_ONLY,
            handler=handler,
            description="admin only",
            allowed_roles=("tenant_admin",),
            resource_resolver=lambda _arguments: "resource:admin",
            resource_authorizer=allow_resource,
        )
        gateway = build_gateway((tool,), audit_sink=sink)

        result = await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=("member",),
            run_id=RUN_ID,
            agent_id="ops",
            tool_name="admin_only",
            arguments={},
            call_id="call-7",
        )

        self.assertTrue(result.get("denied"))
        self.assertEqual(handler.calls, [])


class ToolSchemaTests(unittest.TestCase):
    def test_schemas_only_cover_pinned_tools(self):
        handler = RecordingHandler({"ok": True})
        schemas = tool_schemas_for_llm((
            make_tool("list_items", RiskLevel.READ_ONLY, handler),
        ))

        self.assertEqual([schema["function"]["name"] for schema in schemas], ["list_items"])
        self.assertEqual(schemas[0]["type"], "function")
        self.assertEqual(schemas[0]["function"]["parameters"]["type"], "object")

    def test_local_runtime_has_no_direct_handler_execution_path(self):
        source = (
            Path(__file__).resolve().parents[1] / "deploy" / "local_runtime.py"
        ).read_text(encoding="utf-8")

        self.assertNotIn("_run_tool_handler", source)
        self.assertNotIn("handler=handler.handler", source)
        self.assertNotIn("await handler(augmented)", source)
        self.assertIn("build_run_tool_gateway", source)
        self.assertIn("invoke_tool(", source)


if __name__ == "__main__":
    unittest.main()
