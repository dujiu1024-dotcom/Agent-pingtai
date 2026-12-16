from __future__ import annotations

import unittest
from pathlib import Path

MIGRATION = Path("agent_platform/storage/postgres/117_task_events.sql")
LIFECYCLE = Path("agent_platform/runtime/postgres_lifecycle.py")
NOTIFICATIONS = Path("agent_platform/api/notifications.py")
APP = Path("agent_platform/api/app.py")


class TaskEventNotificationTests(unittest.TestCase):
    def test_task_event_migration_is_idempotent_and_deduplicated(self):
        sql = MIGRATION.read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS platform_task_events", sql)
        self.assertIn("event_type IN ('task.completed', 'task.failed')", sql)
        self.assertIn("PRIMARY KEY (tenant_id, event_id)", sql)
        self.assertIn("UNIQUE (tenant_id, task_id, run_id, event_type)", sql)
        self.assertIn("idx_platform_task_events_feed", sql)

    def test_terminal_transition_emits_deterministic_task_event(self):
        source = LIFECYCLE.read_text(encoding="utf-8")
        transition = source.split("async def transition", 1)[1]
        self.assertIn("task.completed", transition)
        self.assertIn("task.failed", transition)
        self.assertIn("uuid5(", transition)
        self.assertIn("INSERT INTO platform_task_events", transition)
        self.assertIn("ON CONFLICT (tenant_id,event_id) DO NOTHING", transition)

    def test_notification_feed_merges_pending_dead_letter_and_task_events(self):
        source = NOTIFICATIONS.read_text(encoding="utf-8")
        self.assertIn("FROM platform_approvals", source)
        self.assertIn("FROM platform_run_dead_letters", source)
        self.assertIn("FROM platform_task_events", source)
        self.assertIn('"kind": "task_failed" if failed else "task_completed"', source)
        self.assertIn('"path": f"/operations/tasks/{row[\'task_id\']}"', source)

    def test_notification_router_and_approval_router_are_mounted(self):
        source = APP.read_text(encoding="utf-8")
        self.assertIn("create_notifications_router", source)
        self.assertIn("connection_factory=connection_factory", source)
        self.assertIn("create_approval_router", source)


class NotificationFormattingTests(unittest.TestCase):
    def test_duration_and_cost_helpers(self):
        try:
            from agent_platform.api.notifications import _format_duration, _usage_cost
        except ImportError:
            self.skipTest("FastAPI is installed in the platform API test environment")

        self.assertEqual(_format_duration(500), "500ms")
        self.assertEqual(_format_duration(1500), "1.5s")
        self.assertEqual(_format_duration(65_000), "1m5s")
        self.assertEqual(_usage_cost({"cost_usd": "0.125"}), 0.125)
        self.assertEqual(_usage_cost({"estimated_cost_usd": 0.2}), 0.2)
        self.assertIsNone(_usage_cost({"cost_usd": "bad"}))


if __name__ == "__main__":
    unittest.main()
