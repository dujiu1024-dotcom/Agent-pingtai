"""P0-6：due_at 时刻语义、planned_date 只读派生与排期变更留痕。"""
from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent_platform.runtime.postgres_lifecycle import PostgresRunStateStore
from agent_platform.runtime.workbench_tasks import _planned_date, _task_view

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
OLD = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)


class PlannedDateTests(unittest.TestCase):
    def test_planned_date_uses_shanghai_calendar_day(self):
        # UTC 16:30 已经是上海次日。
        self.assertEqual(_planned_date("2026-12-17T16:30:00Z"), "2026-12-18")

    def test_planned_date_is_null_without_scheduled_at(self):
        self.assertIsNone(_planned_date(None))

    def test_planned_date_ignores_due_at(self):
        # 口径：planned_date 只由 scheduled_at 派生；只有 due_at 时应为 null。
        view = _task_view({
            "task_id": "t", "run_id": "r", "agent_id": "a", "status": "queued",
            "due_at": datetime(2026, 12, 17, 15, 59, tzinfo=timezone.utc),
        })
        self.assertIsNone(view["planned_date"])

    def test_task_view_exposes_read_only_planned_date(self):
        view = _task_view({
            "task_id": "t", "run_id": "r", "agent_id": "a", "status": "queued",
            "scheduled_at": datetime(2026, 12, 17, 15, 59, tzinfo=timezone.utc),
        })
        self.assertEqual(view["planned_date"], "2026-12-17")
        self.assertEqual(view["scheduled_at"], "2026-12-17T15:59:00+00:00")


class ScheduleAuditTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, previous, new_due):
        calls = []

        class _Cursor:
            def __init__(self, row):
                self.row = row

            async def fetchone(self):
                return self.row

        class _Transaction:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_exc):
                return False

        class _Connection:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_exc):
                return False

            def transaction(self):
                return _Transaction()

            async def execute(self, sql, params=None):
                normalized = " ".join(str(sql).split())
                calls.append((normalized, params))
                if "SELECT scheduled_at,due_at" in normalized:
                    return _Cursor(previous)
                if normalized.startswith("UPDATE platform_runs"):
                    return _Cursor({"task_id": "task-a"})
                return _Cursor(None)

        async def connect():
            return _Connection()

        changed = await PostgresRunStateStore(connect).update_task_schedule(
            "tenant-a", "task-a", "actor-a",
            scheduled_at=NOW - timedelta(days=1), due_at=new_due,
        )
        return changed, calls

    async def test_due_at_change_writes_old_new_and_modifier_audit(self):
        changed, calls = await self._run(
            {"scheduled_at": NOW - timedelta(days=1), "due_at": OLD}, NOW,
        )

        self.assertTrue(changed)
        audit = [c for c in calls if "platform_identity_audit" in c[0]]
        self.assertEqual(len(audit), 1)
        sql, params = audit[0]
        self.assertIn("task.schedule.update", sql)
        self.assertEqual(params[0], "tenant-a")
        self.assertEqual(params[1], "actor-a")
        self.assertEqual(params[2], "task-a")
        self.assertEqual(params[3], "actor-a")  # actor
        self.assertEqual(json.loads(params[4]), ["due_at"])  # changed_fields
        self.assertEqual(json.loads(params[5])["due_at"], OLD.isoformat())  # before
        self.assertEqual(json.loads(params[6])["due_at"], NOW.isoformat())  # after

    async def test_unchanged_schedule_does_not_spam_audit(self):
        changed, calls = await self._run(
            {"scheduled_at": NOW - timedelta(days=1), "due_at": NOW}, NOW,
        )

        self.assertTrue(changed)
        self.assertFalse(any("platform_identity_audit" in c[0] for c in calls))


class DueContractSourceTests(unittest.TestCase):
    def test_today_filters_on_planned_and_due_date_and_matched_by_echoes_request(self):
        lifecycle = (ROOT / "agent_platform" / "runtime" / "postgres_lifecycle.py").read_text(
            encoding="utf-8",
        )
        workbench = (ROOT / "agent_platform" / "api" / "workbench.py").read_text(
            encoding="utf-8",
        )
        # 契约 7.2-5：today 同时覆盖“计划日在今天”和“截止日在今天”。
        self.assertIn(
            'where+=" AND ((scheduled_at>=%s AND scheduled_at<%s) OR (due_at>=%s AND due_at<%s))"',
            lifecycle,
        )
        self.assertIn("AND scheduled_at IS NULL", lifecycle)
        self.assertIn('"matched_by": due', workbench)
        self.assertIn('"planned_date": _planned_date(row.get("scheduled_at"))', (
            ROOT / "agent_platform" / "runtime" / "workbench_tasks.py"
        ).read_text(encoding="utf-8"))
        self.assertGreaterEqual(workbench.count('"planned_date" in body'), 2)


if __name__ == "__main__":
    unittest.main()
