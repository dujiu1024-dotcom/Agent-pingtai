"""L0/L1/L2 call matrix for the deployment Gateway wiring.

Regression target: the ten registry tools declared a plain ``def``
``resource_authorizer``. The Gateway used to ``await`` it unconditionally, the
resulting ``TypeError`` was swallowed as "denied", and every real call was
silently rejected. This matrix runs the **real** registry tool definitions
(resolver + authorizer + risk), only replacing the database-backed handler, so
the authorizer contract is exercised exactly as production uses it.

Test doubles below use the exact protocol signatures (no ``**kwargs``), so a
signature drift in ``ApprovalVerifier``/``AuditSink`` fails instead of being
hidden.
"""
from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any, Mapping

from agent_platform.approval.policy import RiskLevel
from agent_platform.tools.gateway import ToolDefinition
from agent_platform.tools.idempotency import InMemoryToolEffectStore
from agent_platform.tools.registry_tools import REGISTRY_TOOL_HANDLERS
from deploy.local_tool_gateway import build_run_tool_gateway, invoke_tool

TENANT = "tenant-a"
RUN_ID = "11111111-1111-1111-1111-111111111111"
OTHER_RUN_ID = "99999999-9999-9999-9999-999999999999"
ACTOR = "22222222-2222-2222-2222-222222222222"
APPROVAL_ID = "33333333-3333-3333-3333-333333333333"
REAL_ROLE = "tenant_admin"


class StrictAuditSink:
    """Exact ``AuditSink.record`` signature; no extra keyword tolerance."""

    def __init__(self) -> None:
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
        self.records.append({
            "tenant_id": tenant_id,
            "actor_id": actor_id,
            "action": action,
            "resource": resource,
            "action_digest": action_digest,
            "outcome": outcome,
            "run_id": run_id,
            "agent_id": agent_id,
            "detail": detail,
        })


class StrictApprovalVerifier:
    """Exact ``ApprovalVerifier.consume`` signature, including ``run_id``."""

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
    def __init__(self) -> None:
        self.calls: list[Mapping[str, Any]] = []

    async def __call__(self, arguments: Mapping[str, Any]) -> Any:
        self.calls.append(dict(arguments))
        return {"ok": True, "tool_calls": len(self.calls)}


def _sync_allow(_context: Any, _arguments: Mapping[str, Any]) -> bool:
    return True


async def _async_allow(_context: Any, _arguments: Mapping[str, Any]) -> bool:
    return True


def registry_tool(name: str, handler: Any) -> ToolDefinition:
    """Real registry definition, with only the DB handler replaced.

    ``input_schema`` is dropped because ``jsonschema`` is an optional runtime
    dependency unavailable in the standard-library-only sandbox. Schema
    validation itself is covered by the Gateway unit tests.
    """
    return replace(
        REGISTRY_TOOL_HANDLERS[name], handler=handler, input_schema=None,
    )


def make_gateway(
    tools: tuple[ToolDefinition, ...],
    *,
    audit_sink: StrictAuditSink,
    approval: StrictApprovalVerifier | None = None,
    effects: InMemoryToolEffectStore | None = None,
):
    async def connection_factory() -> Any:  # pragma: no cover - must not be used
        raise AssertionError("tests inject in-memory ports")

    return build_run_tool_gateway(
        tools=tools,
        connection_factory=connection_factory,
        approval_verifier=approval or StrictApprovalVerifier(valid=False),
        audit_sink=audit_sink,
        idempotency_store=effects or InMemoryToolEffectStore(),
    )


def external_tool(authorizer: Any) -> ToolDefinition:
    return ToolDefinition(
        name="wire_transfer",
        risk=RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
        handler=RecordingHandler(),
        description="external side effect",
        allowed_roles=(),
        resource_resolver=lambda _arguments: "ledger:main",
        resource_authorizer=authorizer,
    )


class RegistryToolMatrixTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_registry_tools_are_l0_l1_and_pass_through_gateway(self):
        l0_l1 = {
            name for name, tool in REGISTRY_TOOL_HANDLERS.items()
            if tool.risk in {RiskLevel.READ_ONLY, RiskLevel.INTERNAL_REVERSIBLE}
        }
        # All current registry tools are L0/L1. An L2 addition must extend this
        # matrix instead of silently inheriting the approval-free path.
        self.assertEqual(l0_l1, set(REGISTRY_TOOL_HANDLERS))

        failures: list[str] = []
        for name in sorted(l0_l1):
            with self.subTest(tool=name):
                handler = RecordingHandler()
                sink = StrictAuditSink()
                gateway = make_gateway((registry_tool(name, handler),), audit_sink=sink)

                result = await invoke_tool(
                    gateway,
                    tenant_id=TENANT,
                    actor_id=ACTOR,
                    actor_roles=(REAL_ROLE,),
                    run_id=RUN_ID,
                    agent_id="ops",
                    tool_name=name,
                    arguments={},
                    call_id=f"call-{name}",
                )

                if isinstance(result, Mapping) and result.get("denied"):
                    failures.append(f"{name}: {result.get('error')}")
                    continue
                if len(handler.calls) != 1:
                    failures.append(f"{name}: handler calls={len(handler.calls)}")
                    continue
                outcomes = [row["outcome"] for row in sink.records]
                if outcomes != ["started", "succeeded"]:
                    failures.append(f"{name}: audit={outcomes}")
                    continue
                denied = [row for row in sink.records if row["outcome"] == "denied"]
                if denied:
                    failures.append(f"{name}: unexpected denied audit")

        self.assertEqual(failures, [], "L0/L1 pass rate must stay 100%")

    async def test_sync_authorizer_is_executed_not_swallowed(self):
        handler = RecordingHandler()
        tool = ToolDefinition(
            name="sync_auth",
            risk=RiskLevel.READ_ONLY,
            handler=handler,
            description="sync authorizer",
            resource_resolver=lambda _arguments: "resource:sync",
            resource_authorizer=_sync_allow,
        )
        sink = StrictAuditSink()
        gateway = make_gateway((tool,), audit_sink=sink)

        result = await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=(REAL_ROLE,),
            run_id=RUN_ID,
            agent_id="ops",
            tool_name="sync_auth",
            arguments={},
            call_id="call-sync",
        )

        self.assertEqual(result, {"ok": True, "tool_calls": 1})
        self.assertEqual(len(handler.calls), 1)
        self.assertNotIn(
            "resource access is not authorized",
            [row["error"] for row in sink.records if row["outcome"] == "denied"],
        )

    async def test_async_authorizer_still_works(self):
        handler = RecordingHandler()
        tool = ToolDefinition(
            name="async_auth",
            risk=RiskLevel.READ_ONLY,
            handler=handler,
            description="async authorizer",
            resource_resolver=lambda _arguments: "resource:async",
            resource_authorizer=_async_allow,
        )
        sink = StrictAuditSink()
        gateway = make_gateway((tool,), audit_sink=sink)

        result = await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=(REAL_ROLE,),
            run_id=RUN_ID,
            agent_id="ops",
            tool_name="async_auth",
            arguments={},
            call_id="call-async",
        )

        self.assertEqual(result, {"ok": True, "tool_calls": 1})
        self.assertEqual([row["outcome"] for row in sink.records], ["started", "succeeded"])

    async def test_real_role_values_are_used_not_wildcards(self):
        handler = RecordingHandler()
        sink = StrictAuditSink()
        tool = replace(
            registry_tool("registry_list_agents", handler),
            allowed_roles=(REAL_ROLE,),
        )
        gateway = make_gateway((tool,), audit_sink=sink)

        allowed = await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=(REAL_ROLE,),
            run_id=RUN_ID,
            agent_id="ops",
            tool_name="registry_list_agents",
            arguments={},
            call_id="call-role-ok",
        )
        denied = await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=("viewer",),
            run_id=RUN_ID,
            agent_id="ops",
            tool_name="registry_list_agents",
            arguments={},
            call_id="call-role-denied",
        )

        self.assertEqual(allowed, {"ok": True, "tool_calls": 1})
        self.assertTrue(denied.get("denied"))
        self.assertEqual(len(handler.calls), 1)


class ExternalToolBindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_l2_without_approval_is_denied_and_audited(self):
        tool = external_tool(_async_allow)
        sink = StrictAuditSink()
        gateway = make_gateway((tool,), audit_sink=sink)

        result = await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=(REAL_ROLE,),
            run_id=RUN_ID,
            agent_id="finance",
            tool_name="wire_transfer",
            arguments={"amount": 100},
            call_id="call-l2-denied",
        )

        self.assertTrue(result.get("denied"))
        self.assertEqual(tool.handler.calls, [])
        denied = [row for row in sink.records if row["outcome"] == "denied"]
        self.assertEqual(len(denied), 1)
        self.assertIn("approval", denied[0]["detail"])

    async def test_approval_verifier_receives_the_run_id(self):
        tool = external_tool(_async_allow)
        sink = StrictAuditSink()
        approval = StrictApprovalVerifier(valid=True)
        gateway = make_gateway((tool,), audit_sink=sink, approval=approval)

        await invoke_tool(
            gateway,
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=(REAL_ROLE,),
            run_id=RUN_ID,
            agent_id="finance",
            tool_name="wire_transfer",
            arguments={"amount": 100},
            call_id="call-l2-approved",
            approval_id=APPROVAL_ID,
        )

        self.assertEqual(len(approval.calls), 1)
        self.assertEqual(approval.calls[0]["run_id"], RUN_ID)
        self.assertEqual(approval.calls[0]["approval_id"], APPROVAL_ID)
        self.assertEqual(approval.calls[0]["policy_version"], "1")

    async def test_call_id_keys_the_idempotency_ledger(self):
        tool = external_tool(_async_allow)
        sink = StrictAuditSink()
        approval = StrictApprovalVerifier(valid=True)
        effects = InMemoryToolEffectStore()
        gateway = make_gateway(
            (tool,), audit_sink=sink, approval=approval, effects=effects,
        )
        common = dict(
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=(REAL_ROLE,),
            run_id=RUN_ID,
            agent_id="finance",
            tool_name="wire_transfer",
            arguments={"amount": 100},
            approval_id=APPROVAL_ID,
        )

        first = await invoke_tool(gateway, call_id="call-idem", **common)
        replay = await invoke_tool(gateway, call_id="call-idem", **common)
        other_call = await invoke_tool(gateway, call_id="call-idem-2", **common)

        self.assertEqual(first, {"ok": True, "tool_calls": 1})
        self.assertEqual(replay, first)
        self.assertEqual(other_call, {"ok": True, "tool_calls": 2})
        self.assertEqual(len(tool.handler.calls), 2)
        effect = await effects.get(
            tenant_id=TENANT, run_id=RUN_ID, call_id="call-idem",
        )
        self.assertIsNotNone(effect)
        self.assertEqual(effect.state, "succeeded")

    async def test_other_run_cannot_reuse_the_same_call_id(self):
        tool = external_tool(_async_allow)
        sink = StrictAuditSink()
        effects = InMemoryToolEffectStore()
        gateway = make_gateway(
            (tool,),
            audit_sink=sink,
            approval=StrictApprovalVerifier(valid=True),
            effects=effects,
        )
        common = dict(
            tenant_id=TENANT,
            actor_id=ACTOR,
            actor_roles=(REAL_ROLE,),
            agent_id="finance",
            tool_name="wire_transfer",
            arguments={"amount": 100},
            approval_id=APPROVAL_ID,
            call_id="call-shared",
        )

        await invoke_tool(gateway, run_id=RUN_ID, **common)
        other_run = await invoke_tool(gateway, run_id=OTHER_RUN_ID, **common)

        self.assertEqual(other_run, {"ok": True, "tool_calls": 2})
        self.assertEqual(len(tool.handler.calls), 2)


if __name__ == "__main__":
    unittest.main()
