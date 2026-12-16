"""Real-PostgreSQL checks for B2 finance audit vocabulary and self-approval.

Enabled only with ``AGENT_PLATFORM_TEST_DSN`` like the other PostgreSQL
integration tests. The migration-applied schema is the source of truth here:
``platform_identity_audit.outcome`` accepts succeeded/denied/failed, and
``PostgresApprovalRepository.decide`` must honour the self-approval switch.
"""
from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from agent_platform.approval.service import ApprovalRecord, PostgresApprovalRepository
from agent_platform.finance.ledger import FINANCE_APPROVAL_ACTION
from agent_platform.security.audit import PostgresAuditWriter

DSN = os.environ.get("AGENT_PLATFORM_TEST_DSN")


@unittest.skipUnless(DSN, "AGENT_PLATFORM_TEST_DSN is not configured")
class FinanceAuditAndSelfApprovalIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        import psycopg
        from psycopg.rows import dict_row

        self._dict_row = dict_row
        self._connect = psycopg.AsyncConnection.connect
        self.tenant_id = f"finance-b2-{uuid4().hex[:12]}"

        async def connection_factory():
            return await self._connect(DSN, row_factory=self._dict_row)

        self.connection_factory = connection_factory
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            await conn.execute(
                "INSERT INTO platform_tenants (tenant_id, display_name) VALUES (%s, %s)",
                (self.tenant_id, "finance b2 verification"),
            )
            await conn.commit()

    async def asyncTearDown(self) -> None:
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            await conn.execute(
                "DELETE FROM platform_approvals WHERE tenant_id=%s", (self.tenant_id,),
            )
            await conn.execute(
                "DELETE FROM platform_tenants WHERE tenant_id=%s", (self.tenant_id,),
            )
            await conn.commit()

    async def test_identity_audit_accepts_finance_terminal_outcomes(self):
        writer = PostgresAuditWriter(self.connection_factory)
        await writer.record(
            tenant_id=self.tenant_id, actor_id="owner",
            action="finance.entry.create", subject_id="main",
            outcome="succeeded", detail={"ledger_id": "main"},
        )
        await writer.record(
            tenant_id=self.tenant_id, actor_id="owner",
            action="finance.entry.create", subject_id="main",
            outcome="failed", detail={"ledger_id": "main", "reason": "validation"},
        )
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            cursor = await conn.execute(
                """SELECT outcome FROM platform_identity_audit
                   WHERE tenant_id=%s AND action='finance.entry.create'
                   ORDER BY created_at""",
                (self.tenant_id,),
            )
            rows = await cursor.fetchall()
        self.assertEqual([row["outcome"] for row in rows], ["succeeded", "failed"])

    async def _pending_approval(self) -> ApprovalRecord:
        now = datetime.now(timezone.utc)
        return ApprovalRecord(
            approval_id=str(uuid4()), tenant_id=self.tenant_id, run_id=None,
            action=FINANCE_APPROVAL_ACTION, resource="finance:ledger:main",
            risk_level=2, action_hash="d" * 64, requested_by="owner",
            decided_by=None, status="pending",
            expires_at=now + timedelta(minutes=15), policy_version="1",
        )

    async def test_repository_self_approval_flag_false_denies(self):
        repository = PostgresApprovalRepository(self.connection_factory)
        record = await self._pending_approval()
        await repository.create(record)
        decided = await repository.decide(
            self.tenant_id, record.approval_id, approver_id="owner",
            approved=True, now=datetime.now(timezone.utc),
            allow_self_approval=False,
        )
        self.assertFalse(decided)
        self.assertEqual((await repository.get(self.tenant_id, record.approval_id)).status,
                         "pending")

    async def test_repository_self_approval_flag_true_allows(self):
        repository = PostgresApprovalRepository(self.connection_factory)
        record = await self._pending_approval()
        await repository.create(record)
        decided = await repository.decide(
            self.tenant_id, record.approval_id, approver_id="owner",
            approved=True, now=datetime.now(timezone.utc),
            allow_self_approval=True,
        )
        self.assertTrue(decided)
        self.assertEqual((await repository.get(self.tenant_id, record.approval_id)).status,
                         "approved")


if __name__ == "__main__":
    unittest.main()
