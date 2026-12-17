"""Single-owner self approval: explicit confirmation per decision.

The old finance-only env switch was replaced by the PM-approved single-owner
rule: only one available approver + explicit confirmation on every decision.
"""
from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from agent_platform.approval.service import ApprovalRecord, ApprovalService
from agent_platform.finance.ledger import FINANCE_APPROVAL_ACTION


class FakeApprovalRepository:
    def __init__(self, record: ApprovalRecord) -> None:
        self.record = record
        self.last_allow_self_approval = False

    async def get(self, tenant_id: str, approval_id: str) -> ApprovalRecord | None:
        if tenant_id != self.record.tenant_id or approval_id != self.record.approval_id:
            return None
        return self.record

    async def decide(self, tenant_id: str, approval_id: str, *, approver_id: str,
                     approved: bool, now: datetime,
                     allow_self_approval: bool = False) -> bool:
        self.last_allow_self_approval = allow_self_approval
        self.record = replace(
            self.record, status="approved" if approved else "rejected",
            decided_by=approver_id,
        )
        return True


def pending(action: str) -> ApprovalRecord:
    now = datetime.now(timezone.utc)
    return ApprovalRecord(
        approval_id="approval-1", tenant_id="tenant-a", run_id=None,
        action=action, resource="finance:ledger:main", risk_level=2,
        action_hash="digest", requested_by="owner", decided_by=None,
        status="pending", expires_at=now + timedelta(minutes=15),
    )


class FinanceSelfApprovalTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_denies_self_approval(self):
        repository = FakeApprovalRepository(pending(FINANCE_APPROVAL_ACTION))
        service = ApprovalService(repository)
        with self.assertRaises(PermissionError):
            await service.decide(
                tenant_id="tenant-a", approval_id="approval-1",
                approver_id="owner", approved=True,
            )
        self.assertEqual(repository.record.status, "pending")

    async def test_single_owner_with_confirmation_allows_finance_action(self):
        repository = FakeApprovalRepository(pending(FINANCE_APPROVAL_ACTION))
        service = ApprovalService(
            repository,
            self_approval_allowed=lambda record: record.action == FINANCE_APPROVAL_ACTION,
        )
        self.assertTrue(await service.decide(
            tenant_id="tenant-a", approval_id="approval-1",
            approver_id="owner", approved=True,
            confirm_self_approval=True,
        ))
        self.assertEqual(repository.record.status, "approved")
        self.assertTrue(repository.last_allow_self_approval)

    async def test_non_self_approver_passes_flag_false(self):
        repository = FakeApprovalRepository(pending(FINANCE_APPROVAL_ACTION))
        service = ApprovalService(
            repository,
            self_approval_allowed=lambda record: True,
        )
        self.assertTrue(await service.decide(
            tenant_id="tenant-a", approval_id="approval-1",
            approver_id="approver-2", approved=True,
        ))
        self.assertFalse(repository.last_allow_self_approval)

    async def test_switch_does_not_open_other_actions(self):
        repository = FakeApprovalRepository(pending("some.other.action"))
        service = ApprovalService(
            repository,
            self_approval_allowed=lambda record: record.action == FINANCE_APPROVAL_ACTION,
        )
        with self.assertRaises(PermissionError):
            await service.decide(
                tenant_id="tenant-a", approval_id="approval-1",
                approver_id="owner", approved=True,
                confirm_self_approval=True,
            )


if __name__ == "__main__":
    unittest.main()
