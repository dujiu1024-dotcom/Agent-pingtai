"""契约 7.3：单审批人自批只能收紧，不能放宽。

`AGENT_PLATFORM_FINANCE_STRICT_APPROVAL` 打开时，即使租户只有一个可用审批人
也拒绝自批；关闭时仍要求 active 审批人数恰好为 1。不存在任何“允许自批”开关。
"""
from __future__ import annotations

import unittest

from agent_platform.approval.approvers import allow_single_approver_self_approval


class _Cursor:
    def __init__(self, row):
        self._row = row

    async def fetchone(self):
        return self._row


class _Connection:
    def __init__(self, approvers: int):
        self._approvers = approvers

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def execute(self, _sql, _params=None):
        return _Cursor({"approvers": self._approvers})


def _factory(approvers: int):
    async def connect():
        return _Connection(approvers)

    return connect


class StrictApprovalKillSwitchTests(unittest.IsolatedAsyncioTestCase):
    async def test_strict_mode_refuses_self_approval_without_counting(self):
        calls = 0

        async def connect():
            nonlocal calls
            calls += 1
            raise AssertionError("strict mode must not consult approver counts")

        allowed = await allow_single_approver_self_approval(
            connect, tenant_id="tenant-a", permission_key="finance.approve",
            strict=True,
        )
        self.assertFalse(allowed)
        self.assertEqual(calls, 0)

    async def test_non_strict_requires_exactly_one_active_approver(self):
        for count, expected in ((1, True), (2, False), (0, False)):
            with self.subTest(approvers=count):
                allowed = await allow_single_approver_self_approval(
                    _factory(count), tenant_id="tenant-a",
                    permission_key="finance.approve", strict=False,
                )
                self.assertEqual(allowed, expected)


if __name__ == "__main__":
    unittest.main()
