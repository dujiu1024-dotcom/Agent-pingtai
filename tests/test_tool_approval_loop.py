"""B1-04: trusted tool-approval closed loop (gateway -> executor -> decision)."""
from __future__ import annotations

import json
import os
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
from uuid import UUID, uuid4

from agent_platform.approval.executor import (
    ApprovalExecutionFailed,
    ApprovalResolution,
    RunPausedForApproval,
    ToolApprovalCoordinator,
)
from agent_platform.approval.policy import ActionRequest, RiskLevel
from agent_platform.approval.service import ApprovalRecord, ApprovalService
from agent_platform.runtime.lifecycle import (
    InMemoryRunStateStore,
    RunLifecycleManager,
    RunSnapshot,
    RunStatus,
)
from agent_platform.tools.gateway import (
    SupervisedToolGateway,
    ToolApprovalRequired,
    ToolDefinition,
    ToolExecutionDenied,
)
from agent_platform.tools.idempotency import InMemoryToolEffectStore

try:  # pragma: no cover - dependency guard
    from deploy import local_runtime
    _LOCAL_ERROR: Exception | None = None
except Exception as exc:  # pragma: no cover - dependency guard
    local_runtime = None  # type: ignore[assignment]
    _LOCAL_ERROR = exc


class MemoryApprovalRepository:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ApprovalRecord] = {}

    async def create(self, record: ApprovalRecord) -> None:
        self.records[(record.tenant_id, record.approval_id)] = record

    async def get(self, tenant_id: str, approval_id: str) -> ApprovalRecord | None:
        return self.records.get((tenant_id, approval_id))

    async def list_pending(self, tenant_id: str, *, limit: int):
        return [
            record for (tenant, _), record in self.records.items()
            if tenant == tenant_id and record.status == "pending"
        ][:limit]

    async def decide(self, tenant_id, approval_id, *, approver_id, approved, now,
                     allow_self_approval: bool = False) -> bool:
        key = (tenant_id, approval_id)
        record = self.records.get(key)
        if record is None or record.status != "pending":
            return False
        self.records[key] = replace(
            record, status="approved" if approved else "rejected",
            decided_by=approver_id,
        )
        return True

    async def revoke(self, tenant_id, approval_id, *, actor_id, now, allow_admin=False) -> bool:
        key = (tenant_id, approval_id)
        record = self.records.get(key)
        if record is None or record.status != "pending":
            return False
        self.records[key] = replace(record, status="revoked", decided_by=actor_id)
        return True

    async def find_by_call(self, tenant_id, run_id, call_id) -> ApprovalRecord | None:
        for record in self.records.values():
            if (
                record.tenant_id == tenant_id
                and record.run_id == run_id
                and record.call_id == call_id
            ):
                return record
        return None


def approval_signal(
    *, action: str = "send_message", resource: str = "customer:1",
    parameters: Mapping[str, Any] | None = None, actor_id: str = "actor-1",
) -> ToolApprovalRequired:
    params = dict(parameters or {"target": "customer-1"})
    digest = ActionRequest(
        action=action, resource=resource, parameters=params, actor_id=actor_id,
    ).digest()
    return ToolApprovalRequired(
        tool_name=action, resource=resource, action_digest=digest,
        policy_version="1", reason="valid human approval is required",
    )


class _Audit:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    async def record(self, **kwargs: Any) -> None:
        self.records.append(dict(kwargs))


class _Verifier:
    """Accepts only the expected one-time token bound to the expected Run."""

    def __init__(self, *, approval_id: str, run_id: str) -> None:
        self.approval_id = approval_id
        self.run_id = run_id
        self.calls: list[dict[str, Any]] = []

    async def consume(self, **kwargs: Any) -> bool:
        self.calls.append(dict(kwargs))
        return (
            kwargs.get("approval_id") == self.approval_id
            and kwargs.get("run_id") == self.run_id
        )


class GatewayApprovalSignalTests(unittest.IsolatedAsyncioTestCase):
    def _gateway(self, verifier=None) -> tuple[SupervisedToolGateway, list[str], _Audit]:
        self.executed: list[str] = []
        audit = _Audit()

        async def handler(arguments):
            self.executed.append(str(arguments.get("target")))
            return {"ok": True}

        async def authorize(_context, _arguments):
            return True

        gateway = SupervisedToolGateway(
            tools=(
                ToolDefinition(
                    "send_message", RiskLevel.EXTERNAL_OR_IRREVERSIBLE, handler,
                    allowed_roles=("*",),
                    resource_resolver=lambda args: f"resource:{args.get('target', 'x')}",
                    resource_authorizer=authorize,
                ),
                ToolDefinition(
                    "pay", RiskLevel.FINANCIAL_OR_SECURITY, handler,
                    allowed_roles=("*",),
                    resource_resolver=lambda args: f"resource:{args.get('target', 'x')}",
                    resource_authorizer=authorize,
                ),
            ),
            approval_verifier=verifier or _Verifier(approval_id="unused", run_id="run-1"),
            audit_sink=audit,
            idempotency_store=InMemoryToolEffectStore(),
        )
        return gateway, self.executed, audit

    async def test_l2_without_approval_raises_typed_approval_required(self):
        gateway, executed, audit = self._gateway()
        with self.assertRaises(ToolApprovalRequired) as captured:
            await gateway.call_resolved(
                tenant_id="tenant-a", actor_id="actor-1", actor_roles=("member",),
                tool_name="send_message", arguments={"target": "customer-1"},
                run_id="run-1", agent_id="agent-1", call_id="call-1",
            )
        self.assertEqual(captured.exception.tool_name, "send_message")
        self.assertEqual(len(captured.exception.action_digest), 64)
        self.assertEqual(executed, [])
        self.assertEqual(audit.records[-1]["outcome"], "denied")

    async def test_l3_stays_a_plain_denial(self):
        gateway, executed, _audit = self._gateway()
        with self.assertRaises(ToolExecutionDenied) as captured:
            await gateway.call_resolved(
                tenant_id="tenant-a", actor_id="actor-1", actor_roles=("member",),
                tool_name="pay", arguments={"target": "customer-1"},
                run_id="run-1", agent_id="agent-1", call_id="call-1",
                approval_id="approval-1",
            )
        self.assertNotIsInstance(captured.exception, ToolApprovalRequired)
        self.assertEqual(executed, [])

    async def test_wildcard_role_admits_any_authenticated_actor(self):
        class PermissiveVerifier:
            async def consume(self, **_kwargs):
                return True

        gateway, _executed, _audit = self._gateway(PermissiveVerifier())
        definition = gateway.registered_tools[0]
        self.assertEqual(definition.allowed_roles, ("*",))
        result = await gateway.call_resolved(
            tenant_id="tenant-a", actor_id="actor-1", actor_roles=("member",),
            tool_name="send_message", arguments={"target": "customer-1"},
            run_id="run-1", agent_id="agent-1", call_id="call-1",
            approval_id="approval-1",
        )
        self.assertEqual(result, {"ok": True})


class ToolApprovalCoordinatorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.now = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
        self.repository = MemoryApprovalRepository()
        self.service = ApprovalService(self.repository, clock=lambda: self.now)
        self.paused_tasks: list[str] = []
        self.resumed_tasks: list[str] = []
        self.paused_runs: list[tuple[str, str]] = []

        async def pause_task(*, tenant_id, task_id):
            self.paused_tasks.append(task_id)

        async def resume_task(*, tenant_id, task_id):
            self.resumed_tasks.append(task_id)

        async def pause_run(*, tenant_id, run_id, approval_id, reason):
            self.paused_runs.append((run_id, approval_id))

        self.coordinator = ToolApprovalCoordinator(
            service=self.service,
            find_for_call=self.repository.find_by_call,
            pause_task=pause_task, resume_task=resume_task, pause_run=pause_run,
            clock=lambda: self.now,
        )

    async def _resolve(self, *, parameters=None):
        return await self.coordinator.resolve(
            tenant_id="tenant-a", run_id="run-1", task_id="task-1",
            call_id="call-1", actor_id="actor-1",
            parameters=dict(parameters or {"target": "customer-1"}),
            required=approval_signal(parameters=parameters),
        )

    async def test_pending_request_creates_approval_and_pauses_task_and_run(self):
        resolution = await self._resolve()
        self.assertTrue(resolution.paused)
        self.assertIsNone(resolution.retry_approval_id)
        self.assertEqual(resolution.status, "pending")
        self.assertEqual(self.paused_tasks, ["task-1"])
        self.assertEqual(len(self.paused_runs), 1)
        self.assertEqual(self.paused_runs[0][0], "run-1")
        stored = await self.repository.get("tenant-a", resolution.approval_id)
        self.assertIsNotNone(stored)
        # 审批归属 Run：写路径不写 task_id，任务关联靠 run_id join 推导。
        self.assertIsNone(stored.task_id)
        self.assertEqual(stored.call_id, "call-1")
        self.assertEqual(stored.run_id, "run-1")

    async def test_approved_approval_is_reused_and_retried(self):
        first = await self._resolve()
        record = await self.repository.get("tenant-a", first.approval_id)
        self.repository.records[("tenant-a", first.approval_id)] = replace(
            record, status="approved", decided_by="approver-1",
        )

        second = await self._resolve()
        self.assertFalse(second.paused)
        self.assertEqual(second.status, "approved")
        self.assertEqual(second.retry_approval_id, first.approval_id)
        self.assertEqual(self.resumed_tasks, ["task-1"])
        self.assertEqual(len(self.repository.records), 1)

    async def test_rejected_approval_fails_closed(self):
        first = await self._resolve()
        record = await self.repository.get("tenant-a", first.approval_id)
        self.repository.records[("tenant-a", first.approval_id)] = replace(
            record, status="rejected", decided_by="approver-1",
        )
        resolution = await self._resolve()
        self.assertFalse(resolution.paused)
        self.assertEqual(resolution.status, "rejected")
        self.assertIsNone(resolution.retry_approval_id)

    async def test_expired_pending_approval_fails_closed(self):
        first = await self._resolve()
        self.now = self.now + timedelta(minutes=16)
        resolution = await self._resolve()
        self.assertFalse(resolution.paused)
        self.assertEqual(resolution.status, "expired")
        self.assertEqual(self.repository.records[("tenant-a", first.approval_id)].status, "pending")

    async def test_same_call_id_with_different_parameters_cannot_reuse_approval(self):
        first = await self._resolve()
        record = await self.repository.get("tenant-a", first.approval_id)
        self.repository.records[("tenant-a", first.approval_id)] = replace(
            record, status="approved", decided_by="approver-1",
        )
        with self.assertRaises(ApprovalExecutionFailed) as captured:
            await self._resolve(parameters={"target": "another-customer"})
        self.assertEqual(captured.exception.status, "binding_mismatch")


class ApprovalDecisionIdempotencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.now = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
        self.repository = MemoryApprovalRepository()
        self.service = ApprovalService(self.repository, clock=lambda: self.now)
        self.record = await self.service.request(
            tenant_id="tenant-a", actor_id="requester", action="send_message",
            resource="customer:1", parameters={"target": "customer-1"},
            risk_level=RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
            run_id="run-1", call_id="call-1",
        )

    async def test_same_decision_replay_is_idempotent_and_conflict_is_rejected(self):
        self.assertTrue(await self.service.decide(
            tenant_id="tenant-a", approval_id=self.record.approval_id,
            approver_id="approver-1", approved=True,
        ))
        self.assertTrue(await self.service.decide(
            tenant_id="tenant-a", approval_id=self.record.approval_id,
            approver_id="approver-1", approved=True,
        ))
        self.assertFalse(await self.service.decide(
            tenant_id="tenant-a", approval_id=self.record.approval_id,
            approver_id="approver-1", approved=False,
        ))
        self.assertFalse(await self.service.decide(
            tenant_id="tenant-a", approval_id=self.record.approval_id,
            approver_id="approver-2", approved=True,
        ))


class PausedRunTransitionTests(unittest.IsolatedAsyncioTestCase):
    async def test_paused_run_can_fail_after_approval_denial(self):
        store = InMemoryRunStateStore()
        manager = RunLifecycleManager(store)
        await store.create("tenant-a", "run-1")
        await manager.start("tenant-a", "run-1")
        paused = await manager.pause("tenant-a", "run-1", checkpoint_ref="checkpoint-1")
        self.assertEqual(paused.status, RunStatus.PAUSED)
        failed = await manager.finish(
            "tenant-a", "run-1", RunStatus.FAILED,
            error="approval rejected by human approver",
        )
        self.assertEqual(failed.status, RunStatus.FAILED)

    async def test_other_terminal_transitions_stay_illegal(self):
        store = InMemoryRunStateStore()
        await store.create("tenant-a", "run-1")
        await store.transition(
            RunSnapshot("tenant-a", "run-1", RunStatus.RUNNING, 1),
            expected_version=1,
        )
        await store.transition(
            RunSnapshot("tenant-a", "run-1", RunStatus.PAUSED, 2),
            expected_version=2,
        )
        with self.assertRaises(ValueError):
            await store.transition(
                RunSnapshot("tenant-a", "run-1", RunStatus.SUCCEEDED, 3),
                expected_version=3,
            )


class _Cursor:
    def __init__(self, row: Any = None) -> None:
        self._row = row

    async def fetchone(self):
        return self._row


class _CaptureConnection:
    def __init__(self) -> None:
        self.audit_params: list[tuple[Any, ...]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def transaction(self):
        return self

    async def execute(self, query, params):
        if "INSERT INTO platform_tool_audit" in query:
            self.audit_params.append(tuple(params))
        return _Cursor()


class ApprovalAuditRedactionTests(unittest.IsolatedAsyncioTestCase):
    async def test_approval_audit_redacts_sensitive_parameters(self):
        from agent_platform.approval.service import PostgresApprovalRepository

        connection = _CaptureConnection()
        repository = PostgresApprovalRepository(lambda: _resolved(connection))
        record = ApprovalRecord(
            approval_id="00000000-0000-0000-0000-000000000015",
            tenant_id="tenant-a",
            run_id="00000000-0000-0000-0000-0000000000aa",
            action="send_message", resource="customer:1", risk_level=2,
            action_hash="a" * 64, requested_by="actor-1", decided_by=None,
            status="pending", expires_at=_fixed_now() + timedelta(minutes=5),
            task_id="00000000-0000-0000-0000-0000000000bb", call_id="call-1",
            parameters={"target": "customer-1", "api_key": "sk-super-secret-value"},
        )
        await repository.create(record)
        self.assertEqual(len(connection.audit_params), 1)
        detail = connection.audit_params[0][4]
        self.assertIn("[REDACTED]", detail)
        self.assertNotIn("sk-super-secret-value", detail)
        self.assertIn("customer-1", detail)


async def _resolved(value):
    return value


def _fixed_now() -> datetime:
    return datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)


class _RunVerifierConnection:
    """Fake verifier connection capturing the run-bound consume parameters."""

    def __init__(self) -> None:
        self.params: tuple[Any, ...] | None = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def transaction(self):
        return self

    async def execute(self, _query, params):
        self.params = tuple(params)
        return _Cursor({"approval_id": params[1]})


class ApprovalConsumeRunBindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_gateway_consume_is_bound_to_the_run(self):
        from agent_platform.approval.postgres import PostgresApprovalVerifier

        connection = _RunVerifierConnection()
        verifier = PostgresApprovalVerifier(lambda: _resolved(connection))
        consumed = await verifier.consume(
            tenant_id="tenant-a", approval_id="00000000-0000-0000-0000-000000000015",
            action_digest="a" * 64, policy_version="1",
            run_id="00000000-0000-0000-0000-0000000000aa",
        )
        self.assertTrue(consumed)
        self.assertEqual(len(connection.params), 5)
        self.assertEqual(
            connection.params[4],
            UUID("00000000-0000-0000-0000-0000000000aa"),
        )


@unittest.skipUnless(
    _LOCAL_ERROR is None, f"local runtime dependencies missing: {_LOCAL_ERROR}"
)
class CallToolApprovalLoopTests(unittest.IsolatedAsyncioTestCase):
    def _gateway(self, calls: list[dict[str, Any]], verifier: _Verifier):
        async def handler(arguments):
            calls.append(dict(arguments))
            return {"receipt": "r-1"}

        async def authorize(_context, _arguments):
            return True

        effects = InMemoryToolEffectStore()
        gateway = SupervisedToolGateway(
            tools=(
                ToolDefinition(
                    "send_message", RiskLevel.EXTERNAL_OR_IRREVERSIBLE, handler,
                    allowed_roles=("*",),
                    resource_resolver=lambda args: f"resource:{args.get('target', 'x')}",
                    resource_authorizer=authorize,
                ),
            ),
            approval_verifier=verifier,
            audit_sink=_Audit(),
            idempotency_store=effects,
        )
        return gateway, effects

    async def test_approved_call_retries_once_with_run_and_call_id(self):
        calls: list[dict[str, Any]] = []
        verifier = _Verifier(approval_id="approval-1", run_id="run-1")
        gateway, effects = self._gateway(calls, verifier)

        class Coordinator:
            async def resolve(self, **_kwargs):
                return ApprovalResolution(
                    approval_id="approval-1", status="approved", paused=False,
                    retry_approval_id="approval-1",
                )

        result = await local_runtime._call_tool(
            gateway,
            tool_name="send_message", arguments={"target": "customer-1"},
            tenant_id="tenant-a", actor_id="actor-1", actor_roles=("member",),
            run_id="run-1", agent_id="agent-1", call_id="call-1",
            approval_coordinator=Coordinator(), task_id="task-1",
        )
        self.assertEqual(result, {"receipt": "r-1"})
        self.assertEqual(len(calls), 1)
        self.assertEqual(verifier.calls[-1]["approval_id"], "approval-1")
        self.assertEqual(verifier.calls[-1]["run_id"], "run-1")
        effect = await effects.get(tenant_id="tenant-a", run_id="run-1", call_id="call-1")
        self.assertIsNotNone(effect)
        self.assertEqual(effect.state, "succeeded")

    async def test_pending_approval_pauses_the_run(self):
        calls: list[dict[str, Any]] = []
        gateway, _effects = self._gateway(calls, _Verifier(approval_id="x", run_id="run-1"))

        class Coordinator:
            async def resolve(self, **_kwargs):
                return ApprovalResolution(
                    approval_id="approval-1", status="pending", paused=True,
                )

        with self.assertRaises(RunPausedForApproval) as captured:
            await local_runtime._call_tool(
                gateway,
                tool_name="send_message", arguments={"target": "customer-1"},
                tenant_id="tenant-a", actor_id="actor-1", actor_roles=("member",),
                run_id="run-1", agent_id="agent-1", call_id="call-1",
                approval_coordinator=Coordinator(), task_id="task-1",
            )
        self.assertEqual(captured.exception.approval_id, "approval-1")
        self.assertEqual(calls, [])

    async def test_rejected_approval_fails_the_run(self):
        calls: list[dict[str, Any]] = []
        gateway, _effects = self._gateway(calls, _Verifier(approval_id="x", run_id="run-1"))

        class Coordinator:
            async def resolve(self, **_kwargs):
                return ApprovalResolution(
                    approval_id="approval-1", status="rejected", paused=False,
                )

        with self.assertRaises(ApprovalExecutionFailed) as captured:
            await local_runtime._call_tool(
                gateway,
                tool_name="send_message", arguments={"target": "customer-1"},
                tenant_id="tenant-a", actor_id="actor-1", actor_roles=("member",),
                run_id="run-1", agent_id="agent-1", call_id="call-1",
                approval_coordinator=Coordinator(), task_id="task-1",
            )
        self.assertEqual(captured.exception.status, "rejected")
        self.assertEqual(calls, [])

    async def test_actor_roles_come_from_the_identity_repository(self):
        class Repo:
            async def get_authorization_context(self, *, tenant_id, user_id):
                self.asked = (tenant_id, user_id)

                class Context:
                    tenant_roles = frozenset({"member"})
                    effective_role_ids = frozenset({"ops"})

                return Context()

        repo = Repo()
        roles = await local_runtime._resolve_actor_roles(
            repo, tenant_id="tenant-a",
            actor_id="00000000-0000-0000-0000-0000000000cc",
        )
        self.assertEqual(roles, ("member", "ops"))
        self.assertEqual(
            repo.asked, ("tenant-a", "00000000-0000-0000-0000-0000000000cc"),
        )
        self.assertEqual(
            await local_runtime._resolve_actor_roles(
                repo, tenant_id="tenant-a", actor_id="platform-system",
            ),
            (),
        )


DSN = os.environ.get("AGENT_PLATFORM_TEST_DSN")


@unittest.skipUnless(DSN, "AGENT_PLATFORM_TEST_DSN is not configured")
class ApprovalBindingPostgresTests(unittest.IsolatedAsyncioTestCase):
    """Real PostgreSQL: run-bound consumption, one-time use and audit redaction."""

    async def asyncSetUp(self) -> None:
        import psycopg
        from psycopg.rows import dict_row

        self._connect = psycopg.AsyncConnection.connect
        self._dict_row = dict_row
        self.tenant_id = f"approval-test-{uuid4().hex[:12]}"
        self.run_id = str(uuid4())
        self.task_id = str(uuid4())
        self.agent_id = "approval-agent"
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            await conn.execute(
                "INSERT INTO platform_tenants (tenant_id, display_name) VALUES (%s, %s)",
                (self.tenant_id, "approval test tenant"),
            )
            await conn.execute(
                """INSERT INTO platform_agents
                   (tenant_id, agent_id, display_name, role_definition)
                   VALUES (%s, %s, %s, %s)""",
                (self.tenant_id, self.agent_id, "Approval Agent", "test"),
            )
            await conn.execute(
                """INSERT INTO platform_runs
                   (tenant_id, run_id, task_id, agent_id, template_id, template_version,
                    status, created_by, dispatch_ready)
                   VALUES (%s, %s::uuid, %s::uuid, %s, 'local-template', 1,
                           'running', 'actor-1', true)""",
                (self.tenant_id, self.run_id, self.task_id, self.agent_id),
            )
            await conn.execute(
                """INSERT INTO platform_tasks
                   (tenant_id, task_id, actor_id, agent_id, input, status, run_id)
                   VALUES (%s, %s::uuid, 'actor-1', %s, %s::jsonb, 'running', %s::uuid)""",
                (self.tenant_id, self.task_id, self.agent_id,
                 json.dumps({"prompt": "send"}), self.run_id),
            )
            await conn.commit()

    async def asyncTearDown(self) -> None:
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            await conn.execute(
                "DELETE FROM platform_approvals WHERE tenant_id=%s", (self.tenant_id,),
            )
            await conn.execute(
                "DELETE FROM platform_tasks WHERE tenant_id=%s", (self.tenant_id,),
            )
            await conn.execute(
                "DELETE FROM platform_runs WHERE tenant_id=%s", (self.tenant_id,),
            )
            await conn.execute(
                "DELETE FROM platform_agents WHERE tenant_id=%s", (self.tenant_id,),
            )
            await conn.commit()

    async def _factory(self):
        return await self._connect(DSN, row_factory=self._dict_row)

    async def test_approval_binds_task_and_call_and_consumes_once_for_the_run(self):
        from agent_platform.approval.postgres import PostgresApprovalVerifier
        from agent_platform.approval.service import PostgresApprovalRepository

        repository = PostgresApprovalRepository(self._factory)
        service = ApprovalService(repository)
        record = await service.request(
            tenant_id=self.tenant_id, actor_id="actor-1",
            action="send_message", resource="customer:1",
            parameters={"target": "customer-1", "api_key": "sk-must-be-redacted"},
            risk_level=RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
            run_id=self.run_id, call_id="call-1",
        )
        stored = await repository.find_by_call(self.tenant_id, self.run_id, "call-1")
        self.assertIsNotNone(stored)
        self.assertEqual(stored.approval_id, record.approval_id)
        # task 关联由 run_id join 推导（写路径不再写 task_id 列）。
        self.assertEqual(stored.task_id, self.task_id)
        self.assertEqual(stored.call_id, "call-1")

        verifier = PostgresApprovalVerifier(self._factory)
        self.assertFalse(await verifier.consume(
            tenant_id=self.tenant_id, approval_id=record.approval_id,
            action_digest=record.action_hash, run_id=str(uuid4()),
        ))
        self.assertTrue(await service.decide(
            tenant_id=self.tenant_id, approval_id=record.approval_id,
            approver_id="approver-1", approved=True,
        ))
        self.assertTrue(await verifier.consume(
            tenant_id=self.tenant_id, approval_id=record.approval_id,
            action_digest=record.action_hash, run_id=self.run_id,
        ))
        self.assertFalse(await verifier.consume(
            tenant_id=self.tenant_id, approval_id=record.approval_id,
            action_digest=record.action_hash, run_id=self.run_id,
        ))

        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            cur = await conn.execute(
                """SELECT detail FROM platform_tool_audit
                   WHERE tenant_id=%s AND action='approval.request'
                   ORDER BY audit_id DESC LIMIT 1""",
                (self.tenant_id,),
            )
            row = await cur.fetchone()
        self.assertIsNotNone(row)
        self.assertIn("[REDACTED]", row["detail"])
        self.assertNotIn("sk-must-be-redacted", row["detail"])
        self.assertIn("customer-1", row["detail"])

    async def test_task_id_is_not_written_and_legacy_rows_still_read(self):
        """迁移 119：写路径不再写 task_id，存量列值仍可读，按 task 聚合靠 join。"""
        from agent_platform.approval.service import PostgresApprovalRepository

        repository = PostgresApprovalRepository(self._factory)
        service = ApprovalService(repository)
        record = await service.request(
            tenant_id=self.tenant_id, actor_id="actor-1",
            action="send_message", resource="customer:1",
            parameters={"target": "customer-1"},
            risk_level=RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
            run_id=self.run_id, call_id="call-guard",
        )
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            cur = await conn.execute(
                """SELECT task_id FROM platform_approvals
                   WHERE tenant_id=%s AND approval_id=%s""",
                (self.tenant_id, record.approval_id),
            )
            stored_column = (await cur.fetchone())["task_id"]
        self.assertIsNone(stored_column)
        self.assertEqual(
            (await repository.get(self.tenant_id, record.approval_id)).task_id,
            self.task_id,
        )

        # 守卫：新写入携带 task_id 必须被数据库拒绝。
        import psycopg

        with self.assertRaises(psycopg.errors.CheckViolation):
            async with await self._connect(DSN, row_factory=self._dict_row) as conn:
                await conn.execute(
                    """INSERT INTO platform_approvals
                       (tenant_id,approval_id,run_id,task_id,action,resource,risk_level,
                        action_hash,requested_by,status,expires_at)
                       VALUES (%s,%s,%s,%s,'send','customer:1',2,'digest-x',
                               'actor-1','pending',now()+interval '5 minutes')""",
                    (self.tenant_id, uuid4(), self.run_id, self.task_id),
                )

        # 按 task 聚合：join 结果与 run 关联一致（同一 task 下 2 条审批）。
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            cur = await conn.execute(
                """SELECT count(*) AS total
                   FROM platform_approvals a
                   JOIN platform_runs r
                     ON r.tenant_id=a.tenant_id AND r.run_id=a.run_id
                   WHERE a.tenant_id=%s AND r.task_id=%s""",
                (self.tenant_id, self.task_id),
            )
            joined = (await cur.fetchone())["total"]
            cur = await conn.execute(
                """SELECT count(*) AS total FROM platform_approvals
                   WHERE tenant_id=%s AND run_id=%s""",
                (self.tenant_id, self.run_id),
            )
            by_run = (await cur.fetchone())["total"]
        self.assertEqual(joined, by_run)
        self.assertGreaterEqual(joined, 1)


if __name__ == "__main__":
    unittest.main()
