"""审批归属契约（迁移 119）：写路径不写 task_id，读模型由 run join 推导。"""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from agent_platform.approval.service import ApprovalRecord, PostgresApprovalRepository


class _Cursor:
    def __init__(self, row=None) -> None:
        self._row = row

    async def fetchone(self):
        if isinstance(self._row, list):
            return self._row[0] if self._row else None
        return self._row

    async def fetchall(self):
        return self._row or []


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _CaptureConnection:
    def __init__(self, *, row=None) -> None:
        self.queries: list[str] = []
        self.params: list[tuple] = []
        self._row = row

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def transaction(self) -> _Transaction:
        return _Transaction()

    async def execute(self, query, params=()):
        self.queries.append(query)
        self.params.append(tuple(params))
        return _Cursor(self._row)


async def _resolved(value):
    return value


def _record(**overrides) -> ApprovalRecord:
    values = {
        "approval_id": "00000000-0000-0000-0000-000000000001",
        "tenant_id": "tenant-a",
        "run_id": "00000000-0000-0000-0000-0000000000aa",
        "action": "ledger_add_entry",
        "resource": "ledger:main",
        "risk_level": 2,
        "action_hash": "a" * 64,
        "requested_by": "actor-1",
        "decided_by": None,
        "status": "pending",
        "expires_at": datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc),
        "call_id": "call-1",
        "parameters": {"amount": "1.00"},
    }
    values.update(overrides)
    return ApprovalRecord(**values)


class ApprovalWritePathTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_never_writes_task_id(self):
        connection = _CaptureConnection()
        repository = PostgresApprovalRepository(lambda: _resolved(connection))
        await repository.create(_record(task_id="00000000-0000-0000-0000-0000000000bb"))

        insert = connection.queries[0]
        self.assertIn("INSERT INTO platform_approvals", insert)
        self.assertNotIn("task_id", insert)
        # tenant, approval_id, run_id, action, resource, risk_level, action_hash,
        # requested_by, expires_at, policy_version, call_id
        self.assertEqual(len(connection.params[0]), 11)


class ApprovalReadDerivationTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _row(*, effective=None, legacy=None) -> dict:
        return {
            "approval_id": "00000000-0000-0000-0000-000000000001",
            "tenant_id": "tenant-a",
            "run_id": "00000000-0000-0000-0000-0000000000aa",
            "action": "ledger_add_entry",
            "resource": "ledger:main",
            "risk_level": 2,
            "action_hash": "a" * 64,
            "requested_by": "actor-1",
            "decided_by": None,
            "status": "pending",
            "expires_at": datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc),
            "policy_version": "1",
            "call_id": "call-1",
            "effective_task_id": effective,
            "task_id": legacy,
        }

    async def test_run_derived_task_id_wins_over_legacy_column(self):
        connection = _CaptureConnection(row=self._row(
            effective="00000000-0000-0000-0000-0000000000cc",
            legacy="00000000-0000-0000-0000-0000000000dd",
        ))
        repository = PostgresApprovalRepository(lambda: _resolved(connection))
        record = await repository.get("tenant-a", "00000000-0000-0000-0000-000000000001")
        self.assertEqual(record.task_id, "00000000-0000-0000-0000-0000000000cc")
        self.assertIn("COALESCE(r.task_id, a.task_id::text) AS effective_task_id", connection.queries[0])
        self.assertIn("JOIN platform_runs", connection.queries[0])

    async def test_legacy_column_is_used_when_run_has_no_task(self):
        connection = _CaptureConnection(row=self._row(
            effective=None, legacy="00000000-0000-0000-0000-0000000000dd",
        ))
        repository = PostgresApprovalRepository(lambda: _resolved(connection))
        record = await repository.get("tenant-a", "00000000-0000-0000-0000-000000000001")
        self.assertEqual(record.task_id, "00000000-0000-0000-0000-0000000000dd")

    async def test_missing_task_attribution_reads_as_null(self):
        connection = _CaptureConnection(row=self._row())
        repository = PostgresApprovalRepository(lambda: _resolved(connection))
        record = await repository.get("tenant-a", "00000000-0000-0000-0000-000000000001")
        self.assertIsNone(record.task_id)

    async def test_find_by_call_and_pending_also_derive_task_id(self):
        connection = _CaptureConnection(row=[self._row(effective="00000000-0000-0000-0000-0000000000cc")])
        repository = PostgresApprovalRepository(lambda: _resolved(connection))
        found = await repository.find_by_call(
            "tenant-a", "00000000-0000-0000-0000-0000000000aa", "call-1",
        )
        self.assertEqual(found.task_id, "00000000-0000-0000-0000-0000000000cc")
        pending = await repository.list_pending("tenant-a", limit=10)
        self.assertEqual(pending[0].task_id, "00000000-0000-0000-0000-0000000000cc")
        for query in connection.queries:
            if "FROM platform_approvals" in query:
                self.assertIn("effective_task_id", query)


if __name__ == "__main__":
    unittest.main()
