"""P0-2：资源授权器同时支持同步与异步实现，判定结果必须落审计。

registry_tools.py 里的 ``_tenant_roles_allowed`` 是普通同步函数，网关直接
``await`` 会抛 TypeError，被吞成“未授权”，工具在审批之前就被拒绝。这里
用纯标准库覆盖同步允许/拒绝/异常与异步回归，并校验允许判定也写进审计。
"""
from __future__ import annotations

import unittest
from typing import Any

from agent_platform.approval.policy import RiskLevel
from agent_platform.tools.gateway import (
    SupervisedToolGateway,
    ToolDefinition,
    ToolExecutionDenied,
)


class _Audit:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    async def record(self, **kwargs: Any) -> None:
        self.records.append(dict(kwargs))


class _Verifier:
    async def consume(self, **_kwargs: Any) -> bool:
        return True


class _GatewayFactory:
    def __init__(self) -> None:
        self.executed: list[dict[str, Any]] = []

        async def handler(arguments):
            self.executed.append(dict(arguments))
            return {"ok": True}

        self.handler = handler

    def build(self, authorizer, *, name: str = "read") -> tuple[SupervisedToolGateway, _Audit]:
        audit = _Audit()
        gateway = SupervisedToolGateway(
            tools=(
                ToolDefinition(
                    name=name,
                    risk=RiskLevel.READ_ONLY,
                    handler=self.handler,
                    allowed_roles=("*",),
                    resource_resolver=lambda args: f"resource:{args.get('value', 'x')}",
                    resource_authorizer=authorizer,
                ),
            ),
            approval_verifier=_Verifier(),
            audit_sink=audit,
        )
        return gateway, audit


class SynchronousAuthorizerTests(unittest.IsolatedAsyncioTestCase):
    async def test_sync_authorizer_allow_executes_tool(self):
        factory = _GatewayFactory()
        gateway, audit = factory.build(lambda _context, _arguments: True)

        result = await gateway.call_resolved(
            tenant_id="tenant-a", actor_id="actor-a", actor_roles=("member",),
            tool_name="read", arguments={"value": "x"}, run_id="run-a",
        )

        self.assertEqual(result, {"ok": True})
        self.assertEqual(factory.executed, [{"value": "x"}])
        # 允许判定必须持久化到审计，而不是只留在进程内存。
        self.assertTrue(any(
            record["outcome"] == "started"
            and record["detail"] == "authorization=allowed"
            for record in audit.records
        ))
        self.assertFalse(any(record["outcome"] == "denied" for record in audit.records))

    async def test_sync_authorizer_deny_is_audited(self):
        factory = _GatewayFactory()
        gateway, audit = factory.build(lambda _context, _arguments: False)

        with self.assertRaises(ToolExecutionDenied):
            await gateway.call_resolved(
                tenant_id="tenant-a", actor_id="actor-a", actor_roles=("member",),
                tool_name="read", arguments={"value": "x"}, run_id="run-a",
            )

        self.assertEqual(factory.executed, [])
        self.assertEqual(audit.records[-1]["outcome"], "denied")
        self.assertEqual(audit.records[-1]["detail"], "authorization=denied")

    async def test_sync_authorizer_exception_fails_closed_and_records_type(self):
        def broken(_context, _arguments):
            raise RuntimeError("policy backend down")

        factory = _GatewayFactory()
        gateway, audit = factory.build(broken)

        with self.assertRaises(ToolExecutionDenied):
            await gateway.call_resolved(
                tenant_id="tenant-a", actor_id="actor-a", actor_roles=("member",),
                tool_name="read", arguments={"value": "x"}, run_id="run-a",
            )

        self.assertEqual(factory.executed, [])
        self.assertEqual(audit.records[-1]["outcome"], "denied")
        self.assertEqual(audit.records[-1]["detail"], "authorization=error:RuntimeError")


class ApprovalDenialKeepsAuthorizationAuditTests(unittest.IsolatedAsyncioTestCase):
    async def test_allowed_authorization_survives_approval_denial(self):
        from agent_platform.tools.gateway import ToolApprovalRequired
        from agent_platform.tools.idempotency import InMemoryToolEffectStore

        audit = _Audit()

        async def handler(_arguments):
            return {"ok": True}

        gateway = SupervisedToolGateway(
            tools=(
                ToolDefinition(
                    "transfer_money", RiskLevel.EXTERNAL_OR_IRREVERSIBLE, handler,
                    allowed_roles=("*",),
                    resource_resolver=lambda _args: "bank:1",
                    resource_authorizer=lambda _context, _arguments: True,
                ),
            ),
            approval_verifier=_Verifier(),
            audit_sink=audit,
            idempotency_store=InMemoryToolEffectStore(),
        )

        with self.assertRaises(ToolApprovalRequired):
            await gateway.call_resolved(
                tenant_id="tenant-a", actor_id="actor-a", actor_roles=("member",),
                tool_name="transfer_money", arguments={}, run_id="run-a",
                call_id="call-a",
            )

        self.assertIn("authorization=allowed", audit.records[-1]["detail"])


class AsynchronousAuthorizerRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def test_async_authorizer_still_works(self):
        async def allow(_context, _arguments):
            return True

        factory = _GatewayFactory()
        gateway, _audit = factory.build(allow)

        result = await gateway.call_resolved(
            tenant_id="tenant-a", actor_id="actor-a", actor_roles=("member",),
            tool_name="read", arguments={"value": "x"}, run_id="run-a",
        )

        self.assertEqual(result, {"ok": True})
        self.assertEqual(factory.executed, [{"value": "x"}])


class RegistryAuthorizerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_registry_tenant_roles_authorizer_is_accepted(self):
        """registry_tools 的同步授权器必须能在网关里通过，而不是 TypeError。"""
        from agent_platform.tools.registry_tools import _tenant_roles_allowed

        audit = _Audit()

        async def handler(_arguments):
            return {"ok": True}

        gateway = SupervisedToolGateway(
            tools=(
                ToolDefinition(
                    "registry_list_agents", RiskLevel.READ_ONLY, handler,
                    allowed_roles=("*",),
                    resource_resolver=lambda _args: "agents",
                    resource_authorizer=_tenant_roles_allowed,
                ),
            ),
            approval_verifier=_Verifier(),
            audit_sink=audit,
        )

        result = await gateway.call_resolved(
            tenant_id="tenant-a", actor_id="actor-a", actor_roles=("member",),
            tool_name="registry_list_agents", arguments={}, run_id="run-a",
        )

        self.assertEqual(result, {"ok": True})
        self.assertTrue(any(
            record["detail"] == "authorization=allowed" for record in audit.records
        ))



if __name__ == "__main__":
    unittest.main()
