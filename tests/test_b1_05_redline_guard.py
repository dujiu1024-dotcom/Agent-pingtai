"""B1-05 redline guard: three defence layers plus L2 approval acceptance.

Layer ①  register_tool_def refuses payment/install/credential prefixes.
Layer ②  the final trusted registry is asserted clean and the five ledger /
         identity tools are pinned at EXTERNAL_OR_IRREVERSIBLE.
Layer ③  build_tool_definitions takes max(trusted, registry) so a tenant can
         never downgrade an irreversible tool to automatic execution.

The real PostgreSQL integration is intentionally not exercised here: it needs a
live database and is skipped in this environment. Layers ① and ② are pure
in-memory and must always run; layer ③ needs ``jsonschema`` (same dependency the
Gateway itself requires) and is reported as skipped — never as passed — when it
is missing.
"""
from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from agent_platform.approval.policy import RiskLevel
from agent_platform.approval.service import ApprovalService
from agent_platform.control_plane.registry import RegistryVersion
from agent_platform.tools import registry_tools
from agent_platform.tools.gateway import (
    SupervisedToolGateway,
    ToolDefinition,
    ToolExecutionDenied,
)
from agent_platform.tools.idempotency import InMemoryToolEffectStore
from agent_platform.tools.registry_catalog import build_tool_definitions

try:  # Layer ③ validates JSON Schema exactly like the Gateway does.
    import jsonschema  # noqa: F401

    HAS_JSONSCHEMA = True
except ImportError:  # pragma: no cover - depends on the runtime environment
    HAS_JSONSCHEMA = False

REDLINE_TOOLS = (
    "ledger_create",
    "ledger_add_entry",
    "registry_create_agent",
    "registry_update_agent",
    "agent_factory",
)


def _read_only_tool(name: str) -> ToolDefinition:
    async def handler(_arguments):
        return {}

    return ToolDefinition(name=name, risk=RiskLevel.READ_ONLY, handler=handler)


class ToolNameRedlineRegistrationTests(unittest.TestCase):
    """Layer ①: the prefix ban happens before anything is written."""

    def test_reserved_prefixes_raise_and_are_not_registered(self):
        for name in (
            "payment", "payment.run", "payment_run", "payment-x", "Payment.Transfer",
            "install", "install.sh", "install_pkg", "install-runner",
            "credential", "credential.write", "credential_x", "Credential-Read",
        ):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "redline"):
                    registry_tools.register_tool_def(_read_only_tool(name))
                self.assertNotIn(name, registry_tools.REGISTRY_TOOL_HANDLERS)

    def test_non_family_prefixes_still_register(self):
        name = "b1_05_probe_tool"
        registry_tools.register_tool_def(_read_only_tool(name))
        self.addCleanup(registry_tools.REGISTRY_TOOL_HANDLERS.pop, name, None)
        self.assertIn(name, registry_tools.REGISTRY_TOOL_HANDLERS)


class TrustedRegistryRedlineAssertionTests(unittest.TestCase):
    """Layer ②: assertion over the registry after plugin discovery."""

    def test_final_registry_is_clean_and_pins_five_tools_at_l2(self):
        registry_tools.auto_discover_trusted_handlers()
        registry_tools.assert_trusted_registry_redline()

        self.assertEqual(
            sorted(REDLINE_TOOLS), sorted(registry_tools._REDLINE_RISK_TOOLS),
        )
        for name in REDLINE_TOOLS:
            with self.subTest(tool=name):
                definition = registry_tools.REGISTRY_TOOL_HANDLERS[name]
                self.assertIs(
                    definition.risk, RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
                )
        reserved = [
            name for name in registry_tools.REGISTRY_TOOL_HANDLERS
            if registry_tools._RESERVED_TOOL_NAME_PATTERN.match(name)
        ]
        self.assertEqual(reserved, [])

    def test_assertion_rejects_a_reserved_name(self):
        with self.assertRaisesRegex(RuntimeError, "payment/install/credential"):
            registry_tools.assert_trusted_registry_redline(
                {"payment.charge": _read_only_tool("payment.charge")},
            )

    def test_assertion_rejects_a_downgraded_redline_tool(self):
        handlers = dict(registry_tools.REGISTRY_TOOL_HANDLERS)
        handlers["ledger_add_entry"] = replace(
            handlers["ledger_add_entry"], risk=RiskLevel.INTERNAL_REVERSIBLE,
        )
        with self.assertRaisesRegex(RuntimeError, "EXTERNAL_OR_IRREVERSIBLE"):
            registry_tools.assert_trusted_registry_redline(handlers)

    def test_assertion_rejects_a_missing_redline_tool(self):
        handlers = dict(registry_tools.REGISTRY_TOOL_HANDLERS)
        handlers.pop("agent_factory")
        with self.assertRaisesRegex(RuntimeError, "agent_factory"):
            registry_tools.assert_trusted_registry_redline(handlers)


@unittest.skipUnless(
    HAS_JSONSCHEMA,
    "jsonschema is not installed; layer ③ (build_tool_definitions) was NOT executed",
)
class RegistryRiskCannotDowngradeTests(unittest.TestCase):
    """Layer ③: pure in-memory max(trusted, registry) behaviour."""

    def setUp(self):
        async def handler(_arguments):
            return {"ok": True}

        async def authorize(_context, _arguments):
            return True

        self.handler = handler
        self.trusted = ToolDefinition(
            name="ledger_add_entry", risk=RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
            handler=handler, description="Trusted ledger handler",
            resource_resolver=lambda arguments: f"ledger:{arguments.get('ledger_id', 'main')}",
            resource_authorizer=authorize,
        )

    def _build(self, *, trusted, risk_level):
        published = RegistryVersion(
            tenant_id="tenant-b1-05", kind="tool", item_id=trusted.name, version=2,
            definition={
                "risk_level": risk_level,
                "description": "Tenant-published metadata",
                "allowed_roles": ["agent"],
                "input_schema": {"type": "object", "properties": {}},
            },
            status="published", created_by="admin",
            created_at=datetime(2026, 12, 15, tzinfo=timezone.utc),
        )
        return build_tool_definitions(
            published_tools=(published,), trusted_handlers={trusted.name: trusted},
        )[0]

    def test_registry_cannot_lower_l2_to_read_only(self):
        built = self._build(trusted=self.trusted, risk_level="read_only")
        self.assertIs(built.risk, RiskLevel.EXTERNAL_OR_IRREVERSIBLE)
        self.assertIs(built.handler, self.handler)

    def test_registry_cannot_lower_l3(self):
        l3 = replace(self.trusted, risk=RiskLevel.FINANCIAL_OR_SECURITY)
        built = self._build(trusted=l3, risk_level="internal_reversible")
        self.assertIs(built.risk, RiskLevel.FINANCIAL_OR_SECURITY)

    def test_registry_may_still_raise_read_only_to_l2(self):
        read_only = replace(self.trusted, risk=RiskLevel.READ_ONLY)
        built = self._build(trusted=read_only, risk_level="external_or_irreversible")
        self.assertIs(built.risk, RiskLevel.EXTERNAL_OR_IRREVERSIBLE)


class _MemoryApprovalRepository:
    """Minimal platform_approvals stand-in for the approve/reject/expire paths."""

    def __init__(self):
        self.records = {}

    async def create(self, record):
        self.records[(record.tenant_id, record.approval_id)] = record

    async def get(self, tenant_id, approval_id):
        return self.records.get((tenant_id, approval_id))

    async def list_pending(self, tenant_id, *, limit):
        return [
            record for (tenant, _), record in self.records.items()
            if tenant == tenant_id and record.status == "pending"
        ][:limit]

    async def decide(self, tenant_id, approval_id, *, approver_id, approved, now,
                     allow_self_approval: bool = False):
        key = (tenant_id, approval_id)
        record = self.records.get(key)
        if record is None or record.status != "pending" or record.expires_at <= now:
            return False
        if record.requested_by == approver_id:
            return False
        self.records[key] = replace(
            record, status="approved" if approved else "rejected",
            decided_by=approver_id,
        )
        return True

    async def revoke(self, tenant_id, approval_id, *, actor_id, now, allow_admin=False):
        return False

    async def mark_consumed(self, tenant_id, approval_id):
        key = (tenant_id, approval_id)
        self.records[key] = replace(self.records[key], status="consumed")


class _MemoryApprovalVerifier:
    """ApprovalVerifier protocol double mirroring PostgresApprovalVerifier.

    Same guards as the SQL UPDATE: tenant scope, approved status, action digest,
    policy version, expiry and single use. It additionally binds the approval to
    the consuming Run, which the in-memory lifecycle records.
    """

    def __init__(self, repository, clock):
        self.repository = repository
        self.clock = clock

    async def consume(
        self, *, tenant_id, approval_id, action_digest, policy_version="1",
        run_id=None,
    ):
        record = await self.repository.get(tenant_id, approval_id)
        if record is None:
            return False
        if (
            record.status != "approved"
            or record.action_hash != action_digest
            or record.policy_version != policy_version
            or record.expires_at <= self.clock()
            or record.run_id != run_id
        ):
            return False
        await self.repository.mark_consumed(tenant_id, approval_id)
        return True


class _RecordingAuditSink:
    def __init__(self):
        self.records = []

    async def record(self, **kwargs):
        self.records.append(kwargs)


class L2ApprovalAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    """L2 approve / reject / expired paths through SupervisedToolGateway.

    The Gateway requires a ToolEffectStore plus non-empty run_id and call_id for
    EXTERNAL_OR_IRREVERSIBLE tools before it reaches approval consumption, so all
    three are injected here.
    """

    tenant = "tenant-b1-05"
    run_id = "00000000-0000-0000-0000-000000000505"
    actor = "agent-b1-05"
    arguments = {
        "ledger_id": "main",
        "entry_type": "expense",
        "amount": 12,
        "category": "办公费",
        "proof_file_id": "asset-00000001",
    }

    async def asyncSetUp(self):
        self.now = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
        self.executed = []
        self.repository = _MemoryApprovalRepository()
        self.approvals = ApprovalService(self.repository, clock=lambda: self.now)
        self.verifier = _MemoryApprovalVerifier(
            self.repository, clock=lambda: self.now,
        )

        async def handler(arguments):
            self.executed.append(dict(arguments))
            return {"status": "recorded"}

        async def authorize(_context, _arguments):
            return True

        self.gateway = SupervisedToolGateway(
            tools=(ToolDefinition(
                name="ledger_add_entry",
                risk=RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
                handler=handler,
                resource_resolver=lambda arguments: f"ledger:{arguments.get('ledger_id', 'main')}",
                resource_authorizer=authorize,
            ),),
            approval_verifier=self.verifier,
            audit_sink=_RecordingAuditSink(),
            idempotency_store=InMemoryToolEffectStore(),
        )

    async def _request(self, *, ttl=timedelta(minutes=15)):
        return await self.approvals.request(
            tenant_id=self.tenant, actor_id=self.actor, action="ledger_add_entry",
            resource="ledger:main", parameters=self.arguments,
            risk_level=RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
            run_id=self.run_id, ttl=ttl,
        )

    async def _call(self, approval_id, *, call_id="call-b1-05-1", run_id=None):
        return await self.gateway.call(
            tenant_id=self.tenant, actor_id=self.actor, actor_roles=("agent",),
            tool_name="ledger_add_entry", resource="ledger:main",
            arguments=self.arguments, approval_id=approval_id,
            run_id=run_id or self.run_id, call_id=call_id,
        )

    async def test_pending_approval_cannot_execute(self):
        record = await self._request()
        with self.assertRaises(ToolExecutionDenied):
            await self._call(record.approval_id)
        self.assertEqual(self.executed, [])

    async def test_approved_l2_action_executes_once(self):
        record = await self._request()
        self.assertTrue(await self.approvals.decide(
            tenant_id=self.tenant, approval_id=record.approval_id,
            approver_id="human-approver", approved=True,
        ))
        result = await self._call(record.approval_id)
        self.assertEqual(result, {"status": "recorded"})
        self.assertEqual(self.executed, [self.arguments])
        consumed = await self.repository.get(self.tenant, record.approval_id)
        self.assertEqual(consumed.status, "consumed")

        with self.assertRaises(ToolExecutionDenied):
            await self._call(record.approval_id, call_id="call-b1-05-2")
        self.assertEqual(len(self.executed), 1)

    async def test_rejected_l2_action_fails_closed(self):
        record = await self._request()
        self.assertTrue(await self.approvals.decide(
            tenant_id=self.tenant, approval_id=record.approval_id,
            approver_id="human-approver", approved=False,
        ))
        with self.assertRaises(ToolExecutionDenied):
            await self._call(record.approval_id)
        self.assertEqual(self.executed, [])

    async def test_expired_l2_approval_fails_closed(self):
        record = await self._request(ttl=timedelta(minutes=5))
        self.assertTrue(await self.approvals.decide(
            tenant_id=self.tenant, approval_id=record.approval_id,
            approver_id="human-approver", approved=True,
        ))
        self.now = self.now + timedelta(minutes=10)
        with self.assertRaises(ToolExecutionDenied):
            await self._call(record.approval_id)
        self.assertEqual(self.executed, [])

    async def test_approval_cannot_be_replayed_from_another_run(self):
        record = await self._request()
        self.assertTrue(await self.approvals.decide(
            tenant_id=self.tenant, approval_id=record.approval_id,
            approver_id="human-approver", approved=True,
        ))
        with self.assertRaises(ToolExecutionDenied):
            await self._call(
                record.approval_id, run_id="00000000-0000-0000-0000-000000000999",
            )
        self.assertEqual(self.executed, [])

    async def test_approved_l2_action_without_call_id_is_denied_before_approval(self):
        record = await self._request()
        self.assertTrue(await self.approvals.decide(
            tenant_id=self.tenant, approval_id=record.approval_id,
            approver_id="human-approver", approved=True,
        ))
        with self.assertRaisesRegex(ToolExecutionDenied, "idempotency"):
            await self.gateway.call(
                tenant_id=self.tenant, actor_id=self.actor, actor_roles=("agent",),
                tool_name="ledger_add_entry", resource="ledger:main",
                arguments=self.arguments, approval_id=record.approval_id,
                run_id=self.run_id, call_id=None,
            )
        self.assertEqual(self.executed, [])
        still_approved = await self.repository.get(self.tenant, record.approval_id)
        self.assertEqual(still_approved.status, "approved")


if __name__ == "__main__":
    unittest.main()
