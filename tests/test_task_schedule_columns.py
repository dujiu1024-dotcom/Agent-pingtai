from __future__ import annotations

import unittest
from pathlib import Path

MIGRATION = Path("agent_platform/storage/postgres/115_run_schedule.sql")
LIFECYCLE = Path("agent_platform/runtime/postgres_lifecycle.py")
WORKBENCH = Path("agent_platform/runtime/workbench_tasks.py")
API = Path("agent_platform/api/workbench.py")


class RunScheduleMigrationTests(unittest.TestCase):
    def test_migration_targets_only_platform_runs(self):
        sql = MIGRATION.read_text(encoding="utf-8")
        self.assertIn("ALTER TABLE platform_runs", sql)
        self.assertIn("ADD COLUMN IF NOT EXISTS scheduled_at timestamptz", sql)
        self.assertIn("ADD COLUMN IF NOT EXISTS due_at timestamptz", sql)
        self.assertIn("ck_run_due_after_scheduled", sql)
        self.assertIn("due_at IS NULL OR scheduled_at IS NULL OR due_at > scheduled_at", sql)
        self.assertIn("idx_platform_runs_schedule", sql)
        self.assertIn("idx_platform_runs_due", sql)
        self.assertIn("WHERE scheduled_at IS NOT NULL", sql)
        self.assertIn("WHERE due_at IS NOT NULL", sql)
        self.assertNotIn("ALTER TABLE platform_tasks", sql)
        self.assertNotIn("platform_tasks (", sql)
        self.assertNotIn("available_at", sql)

    def test_old_platform_tasks_migration_is_removed(self):
        self.assertFalse(
            Path("agent_platform/storage/postgres/115_task_schedule.sql").exists(),
        )

    def test_claim_gates_on_schedule_without_available_at(self):
        source = LIFECYCLE.read_text(encoding="utf-8")
        self.assertIn("scheduled_at IS NULL OR scheduled_at<=now()", source)
        self.assertIn("ORDER BY priority DESC,COALESCE(scheduled_at,created_at) ASC", source)
        self.assertNotIn("available_at", source)

    def test_retry_run_copies_schedule(self):
        source = LIFECYCLE.read_text(encoding="utf-8")
        retry = source.split("async def create_retry_task_run", 1)[1]
        self.assertIn("scheduled_at,due_at", retry)
        self.assertIn("scheduled_at,due_at\n        FROM platform_runs", retry)

    def test_task_view_exposes_schedule_and_cost(self):
        source = WORKBENCH.read_text(encoding="utf-8")
        for field in ('"scheduled_at"', '"due_at"', '"cost_usd"'):
            self.assertIn(field, source)

    def test_http_contract_has_due_filters_and_patch(self):
        source = API.read_text(encoding="utf-8")
        self.assertIn(
            'due not in (None, "today", "overdue", "unscheduled")', source,
        )
        self.assertIn('"matched_by": due', source)
        self.assertIn('"unscheduled_count": unscheduled', source)
        self.assertIn('@router.patch("/tasks/{task_id}/schedule")', source)


if __name__ == "__main__":
    unittest.main()
