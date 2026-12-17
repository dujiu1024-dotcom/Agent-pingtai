"""P0-3：审批决策后恢复 Run + 单 owner 自审批四条边界。

纯标准库：用内存仓储验证“仅一个可用审批人 + 每次显式确认 + 审计标记”，
以及审批通过后调用 Run 生命周期 request_resume。
"""
from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from agent_platform.approval.approvers import tenant_has_single_approver
from agent_platform.approval.lifecycle_resume import resume_run_after_approval
from agent_platform.approval.service import ApprovalRecord, ApprovalService

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)


def _record(**overrides) -> ApprovalRecord:
    base = ApprovalRecord(
        approval_id="approval-1", tenant_id="tenant-a", run_id="run-a",
        action="send_message", resource="customer:1", risk_level=3,
        action_hash="a" * 64, requested_by="owner", decided_by=None,
        status="pending", expires_at=NOW + timedelta(minutes=10),
    )
    return replace(base, **overrides)


class _Repo:
    def __init__(self, record: ApprovalRecord) -> None:
        self.record = record
        self.decisions: list[dict] = []

    async def get(self, _tenant_id, _approval_id):
        return self.record

    async def decide(
        self, _tenant_id, _approval_id, *, approver_id, approved, now,
        allow_self_approval=False,
    ):
        self.decisions.append({
            "approver_id": approver_id, "approved": approved,
            "allow_self_approval": allow_self_approval,
        })
        self.record = replace(
            self.record, status="approved" if approved else "rejected",
            decided_by=approver_id,
        )
        return True


class SelfApprovalBoundaryTests(unittest.IsolatedAsyncioTestCase):
    def _service(self, *, allowed, record=None):
        repo = _Repo(record or _record())
        service = ApprovalService(
            repo, clock=lambda: NOW, self_approval_allowed=allowed,
        )
        return service, repo

    async def test_single_approver_still_requires_explicit_confirmation(self):
        service, repo = self._service(allowed=lambda _record: True)

        with self.assertRaises(PermissionError):
            await service.decide(
                tenant_id="tenant-a", approval_id="approval-1",
                approver_id="owner", approved=True,
            )

        self.assertEqual(repo.decisions, [])

    async def test_single_approver_with_confirmation_is_marked_self_approval(self):
        service, repo = self._service(allowed=lambda _record: True)

        changed = await service.decide(
            tenant_id="tenant-a", approval_id="approval-1",
            approver_id="owner", approved=True, confirm_self_approval=True,
        )

        self.assertTrue(changed)
        self.assertEqual(repo.decisions[0]["allow_self_approval"], True)

    async def test_second_approver_disables_self_approval(self):
        # 计数为 2 时 predicate 返回 False，即使显式确认也不放行。
        service, repo = self._service(allowed=lambda _record: False)

        with self.assertRaises(PermissionError):
            await service.decide(
                tenant_id="tenant-a", approval_id="approval-1",
                approver_id="owner", approved=True, confirm_self_approval=True,
            )

        self.assertEqual(repo.decisions, [])

    async def test_other_approver_does_not_need_self_confirmation(self):
        service, repo = self._service(allowed=lambda _record: False)

        changed = await service.decide(
            tenant_id="tenant-a", approval_id="approval-1",
            approver_id="reviewer", approved=True,
        )

        self.assertTrue(changed)
        self.assertEqual(repo.decisions[0]["allow_self_approval"], False)

    async def test_async_single_approver_predicate_is_awaited(self):
        async def allowed(_record):
            return True

        service, repo = self._service(allowed=allowed)
        changed = await service.decide(
            tenant_id="tenant-a", approval_id="approval-1",
            approver_id="owner", approved=True, confirm_self_approval=True,
        )

        self.assertTrue(changed)
        self.assertEqual(repo.decisions[0]["allow_self_approval"], True)


class SingleApproverCountTests(unittest.IsolatedAsyncioTestCase):
    async def test_count_uses_active_members_with_permission(self):
        calls = []

        class _Cursor:
            def __init__(self, count):
                self.count = count

            async def fetchone(self):
                return {"approvers": self.count}

        class _Connection:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_exc):
                return False

            async def execute(self, sql, params):
                calls.append((" ".join(str(sql).split()), params))
                return _Cursor(1)

        async def factory():
            return _Connection()

        self.assertTrue(await tenant_has_single_approver(
            factory, tenant_id="tenant-a", permission_key="tool.execute",
        ))
        sql, params = calls[0]
        self.assertIn("platform_tenant_memberships", sql)
        self.assertIn("status = 'active'", sql)
        self.assertEqual(params, ("tenant-a", "tool.execute"))


class RunResumeAfterDecisionTests(unittest.IsolatedAsyncioTestCase):
    async def test_approved_decision_requests_run_resume(self):
        requested = []

        class _Lifecycle:
            async def request_resume(self, tenant_id, run_id):
                requested.append((tenant_id, run_id))

        class _Actor:
            tenant_id = "tenant-a"

        async def resolver(_actor):
            return _Lifecycle()

        status = await resume_run_after_approval(resolver, _Actor(), "run-a")

        self.assertEqual(status, "requested")
        self.assertEqual(requested, [("tenant-a", "run-a")])

    async def test_non_paused_run_does_not_rollback_decision(self):
        class _Lifecycle:
            async def request_resume(self, _tenant_id, _run_id):
                raise ValueError("only a paused Run can be resumed")

        async def resolver(_actor):
            return _Lifecycle()

        class _Actor:
            tenant_id = "tenant-a"

        status = await resume_run_after_approval(resolver, _Actor(), "run-a")
        self.assertTrue(status.startswith("skipped:"))

    async def test_missing_run_is_reported(self):
        class _Lifecycle:
            async def request_resume(self, _tenant_id, _run_id):
                raise KeyError("Run not found")

        async def resolver(_actor):
            return _Lifecycle()

        class _Actor:
            tenant_id = "tenant-a"

        self.assertEqual(
            await resume_run_after_approval(resolver, _Actor(), "run-a"),
            "run_not_found",
        )


if __name__ == "__main__":
    unittest.main()
