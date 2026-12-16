from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent_platform.control_plane.tasks import PostgresTaskCenterService, TaskLease

MIGRATION = Path("agent_platform/storage/postgres/115_task_schedule.sql")
TASKS_SOURCE = Path("agent_platform/control_plane/tasks.py")


class _FakeCursor:
    def __init__(self, row=None):
        self._row = row

    async def fetchone(self):
        return self._row


class _FakeConnection:
    def __init__(self, sink):
        self._sink = sink

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def transaction(self):
        return self

    async def execute(self, sql, params=None):
        self._sink.append((" ".join(str(sql).split()), params))
        return _FakeCursor()


def _service(sink):
    async def connect():
        return _FakeConnection(sink)

    return PostgresTaskCenterService(tenant_id="tenant-a", connection_factory=connect)


def _lease() -> TaskLease:
    return TaskLease(
        tenant_id="tenant-a", task_id="8f14e45f-ea2f-4c1b-9c1e-0f0a9c1e2b3d",
        actor_id="user-a", agent_id="researcher", project_id=None, session_id=None,
        input={"prompt": "整理账单"}, attempts=1, max_attempts=3,
        lease_owner="worker-a",
    )


class TaskScheduleMigrationTests(unittest.TestCase):
    def test_migration_adds_columns_constraint_and_tenant_indexes(self):
        sql = MIGRATION.read_text(encoding="utf-8")
        self.assertIn("ADD COLUMN IF NOT EXISTS scheduled_at timestamptz", sql)
        self.assertIn("ADD COLUMN IF NOT EXISTS due_at timestamptz", sql)
        self.assertIn("idx_platform_tasks_schedule", sql)
        self.assertIn("idx_platform_tasks_due", sql)
        self.assertIn("ck_task_due_after_scheduled", sql)

    def test_due_index_is_tenant_and_status_scoped(self):
        sql = " ".join(MIGRATION.read_text(encoding="utf-8").split())
        self.assertIn(
            "ON platform_tasks (tenant_id, status, due_at)", sql,
        )

    def test_schedule_columns_are_nullable_so_empty_means_unset(self):
        sql = MIGRATION.read_text(encoding="utf-8")
        self.assertNotIn("scheduled_at timestamptz NOT NULL", sql)
        self.assertNotIn("due_at timestamptz NOT NULL", sql)
        self.assertNotIn("DEFAULT now()", sql)


class ScheduleNormalizationTests(unittest.TestCase):
    def test_normalizes_aware_datetimes_to_utc(self):
        scheduled, due = PostgresTaskCenterService._normalize_schedule(
            datetime(2026, 12, 16, 9, 0, tzinfo=timezone(timedelta(hours=8))),
            datetime(2026, 12, 16, 18, 0, tzinfo=timezone(timedelta(hours=8))),
        )
        self.assertEqual(scheduled, datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc))
        self.assertEqual(due, datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc))

    def test_rejects_naive_datetime(self):
        with self.assertRaises(ValueError):
            PostgresTaskCenterService._normalize_schedule(
                datetime(2026, 12, 16, 9, 0), None,
            )

    def test_rejects_due_not_later_than_scheduled(self):
        moment = datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)
        with self.assertRaises(ValueError):
            PostgresTaskCenterService._normalize_schedule(moment, moment)

    def test_allows_due_without_scheduled(self):
        due = datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)
        self.assertEqual(
            PostgresTaskCenterService._normalize_schedule(None, due), (None, due),
        )

    def test_empty_values_stay_empty(self):
        self.assertEqual(
            PostgresTaskCenterService._normalize_schedule(None, None), (None, None),
        )


class ScheduleQueueTests(unittest.TestCase):
    def test_claim_only_picks_tasks_whose_schedule_is_due(self):
        sink = []
        service = _service(sink)
        import asyncio

        claimed = asyncio.run(service.claim_next(worker_id="worker-a", lease_seconds=30))
        self.assertIsNone(claimed)
        sql = sink[-1][0]
        self.assertIn("available_at<=now()", sql)
        self.assertIn("scheduled_at IS NULL OR scheduled_at<=now()", sql)
        self.assertIn("COALESCE(scheduled_at,available_at)", sql)

    def test_fail_backoff_does_not_touch_user_schedule(self):
        sink = []
        service = _service(sink)
        import asyncio

        asyncio.run(service.fail(_lease(), error="boom"))
        sql = sink[-1][0]
        self.assertIn("available_at=now()", sql)
        self.assertNotIn("scheduled_at", sql)
        self.assertNotIn("due_at", sql)


class SerializationTests(unittest.TestCase):
    def test_serialize_exposes_schedule_fields(self):
        now = datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc)
        row = {
            "task_id": "8f14e45f-ea2f-4c1b-9c1e-0f0a9c1e2b3d",
            "actor_id": "user-a", "agent_id": "researcher", "project_id": None,
            "session_id": None, "run_id": None, "status": "queued", "priority": 100,
            "attempts": 0, "input": {"prompt": "x"}, "output": None,
            "last_error": None, "created_at": now, "updated_at": now,
            "finished_at": None, "scheduled_at": now,
            "due_at": now + timedelta(hours=1),
        }
        view = PostgresTaskCenterService._serialize(row)
        self.assertEqual(view["scheduled_at"], now.isoformat())
        self.assertEqual(view["due_at"], (now + timedelta(hours=1)).isoformat())


if __name__ == "__main__":
    unittest.main()
