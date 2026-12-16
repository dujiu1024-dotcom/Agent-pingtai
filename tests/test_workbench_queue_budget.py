"""D4：缺 queue 并发预算时任务不能被计满重试次数，预置后必须能正常领取。

干净环境只有 worker_pool 预算时，worker 每 2s 重新 claim，worker_attempts
0→5 后被僵尸清扫泛化成“重试次数已用尽”，真实的
BudgetExceeded: queue concurrency budget not configured 完全不可见。
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from agent_platform.quotas.concurrency import QuotaConcurrencyLimiter
from agent_platform.quotas.service import Budget, InMemoryQuotaStore, QuotaService
from agent_platform.runtime.lifecycle import RunSnapshot, RunStatus
from agent_platform.runtime.postgres_lifecycle import PostgresRunStateStore
from agent_platform.runtime.workbench_tasks import RunExecutionWorker

ROOT = Path(__file__).resolve().parents[1]
TENANT_ID = "tenant-a"
TASK_ID = "task-a"
RUN_ID = "run-a"


class _QueueStore:
    """最小化的 platform_runs 队列替身，语义与 PostgresRunStateStore 对齐。"""

    def __init__(self) -> None:
        self.status = "queued"
        self.attempts = 0
        self.attempts_history: list[int] = []
        self.last_error: str | None = None
        self.events: list[tuple[str, str]] = []
        self.claims = 0
        self.lease_token = 0
        self.worker_id: str | None = None

    async def claim_workbench_tasks(self, worker_id, *, limit, lease_seconds):
        if self.status != "queued":
            return []
        self.claims += 1
        self.attempts += 1
        self.attempts_history.append(self.attempts)
        self.lease_token += 1
        self.worker_id = worker_id
        return [RunSnapshot(
            TENANT_ID, RUN_ID, RunStatus.QUEUED, 1, lease_token=self.lease_token,
        )]

    async def get_run_record(self, tenant_id, run_id):
        return {
            "run_id": run_id, "task_id": TASK_ID, "created_by": "user-a",
            "session_id": None, "input": {},
        }

    async def get_task_record(self, tenant_id, task_id):
        return {
            "task_id": task_id, "created_by": "user-a", "session_id": None,
            "project_id": None, "input": {},
        }

    async def fail_workbench_task_configuration(
        self, tenant_id, run_id, worker_id, *, error, lease_token,
    ):
        # 与 Postgres 实现一致：立即终态、保留脱敏错误、退掉这次 attempt。
        self.status = "failed"
        self.last_error = error
        self.attempts = max(self.attempts - 1, 0)
        self.events.append(("task.failed", error))
        self.worker_id = None
        return "failed"

    async def release_workbench_attempt(self, tenant_id, run_id, worker_id, *, lease_token):
        self.attempts = max(self.attempts - 1, 0)
        self.worker_id = None
        return True

    async def release_lease(self, tenant_id, run_id, worker_id, *, lease_token):
        if self.worker_id == worker_id:
            self.worker_id = None
        return True

    async def get(self, tenant_id, run_id):
        return RunSnapshot(
            TENANT_ID, RUN_ID, RunStatus(self.status), 2,
            last_error=self.last_error, lease_token=self.lease_token,
        )


def _worker(store: _QueueStore, quota_service: QuotaService) -> RunExecutionWorker:
    return RunExecutionWorker(
        run_store=store,
        executor_resolver=lambda *_args: object(),
        lifecycle_resolver=lambda _tenant: None,
        worker_id="worker-d4",
        lease_seconds=5,
        concurrency_limiter=QuotaConcurrencyLimiter(quota_service),
        worker_pool_scope_id="local",
        queue_scope_resolver=lambda _record: "default",
    )


def _budget(scope_type: str, scope_id: str, limit: int) -> Budget:
    now = datetime.now(timezone.utc)
    return Budget(
        tenant_id=TENANT_ID, scope_type=scope_type, scope_id=scope_id,
        period_start=now - timedelta(minutes=1), period_end=now + timedelta(hours=1),
        hard_concurrency=limit,
    )


class MissingQueueBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_queue_budget_fails_fast_without_burning_retries(self):
        store = _QueueStore()
        worker = _worker(store, QuotaService(InMemoryQuotaStore()))

        outcomes = [await worker.run_once() for _ in range(6)]

        # 只 claim 一次；attempts 从 0→1 后被配置错误退回，不会累加到 5。
        self.assertEqual(store.claims, 1)
        self.assertEqual(store.attempts_history, [1])
        self.assertEqual(store.attempts, 0)
        # 任务直接终态失败，不走僵尸清扫，文案保留真实原因。
        self.assertEqual(store.status, "failed")
        self.assertIn(
            "queue concurrency budget not configured: queue/default",
            store.last_error or "",
        )
        self.assertEqual(store.events, [("task.failed", store.last_error)])
        self.assertEqual(outcomes[0]["failed"], 1)
        self.assertEqual([item["claimed"] for item in outcomes[1:]], [0, 0, 0, 0, 0])


class SeededQueueBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_seeded_queue_budget_lets_worker_claim_and_execute(self):
        service = QuotaService(InMemoryQuotaStore())
        await service.configure(_budget("queue", "default", 8))
        await service.configure(_budget("worker_pool", "local", 4))
        store = _QueueStore()
        worker = _worker(store, service)

        async def execute(_snapshot, _executor, _record):
            store.status = "succeeded"
            return "succeeded"

        worker._execute_claimed = execute

        outcomes = await worker.run_once()

        self.assertEqual(outcomes, {
            "claimed": 1, "succeeded": 1, "failed": 0,
            "cancelled": 0, "skipped": 0, "timed_out": 0,
        })
        self.assertEqual(store.claims, 1)
        self.assertEqual(store.attempts, 1)
        self.assertIsNone(store.last_error)


class ConcurrencyBudgetSeedTests(unittest.TestCase):
    def test_deploy_seed_is_idempotent_and_covers_both_scopes(self):
        sql = (ROOT / "deploy" / "seed_concurrency_budgets.sql").read_text(encoding="utf-8")
        self.assertIn("INSERT INTO platform_quota_budgets", sql)
        self.assertIn("('queue', 'default', 8)", sql)
        self.assertIn("('worker_pool', 'local', 4)", sql)
        self.assertIn(
            "ON CONFLICT (tenant_id, scope_type, scope_id, period_start) DO NOTHING", sql,
        )

    def test_seed_script_requires_dsn_and_tenant(self):
        script = (ROOT / "scripts" / "seed_concurrency_budgets.sh").read_text(encoding="utf-8")
        self.assertIn("PG_DSN", script)
        self.assertIn("TENANT_ID", script)
        self.assertIn("seed_concurrency_budgets.sql", script)

    def test_local_startup_fallback_seeds_queue_budget_too(self):
        source = (ROOT / "agent_platform" / "production.py").read_text(encoding="utf-8")
        self.assertIn('("queue", "default", 8)', source)
        self.assertIn('("worker_pool", "local", 4)', source)


class ConfigurationFailurePersistenceTests(unittest.TestCase):
    def test_configuration_failure_casts_text_task_id_and_keeps_last_error(self):
        source = (
            ROOT / "agent_platform" / "runtime" / "postgres_lifecycle.py"
        ).read_text(encoding="utf-8")
        block = source.split(
            "async def fail_workbench_task_configuration", 1,
        )[1].split("async def ensure_dead_letter", 1)[0]
        # platform_runs.task_id 是 text，platform_task_events.task_id 是 uuid，
        # 少了显式 cast 会整条语句报错、last_error 也落不下来。
        self.assertIn("task_id::uuid", block)
        self.assertIn("last_error=%s", block)
        self.assertIn("worker_attempts=GREATEST", block)


class _RecordingCursor:
    def __init__(self, row=None):
        self._row = row

    async def fetchone(self):
        return self._row

    async def fetchall(self):
        return [self._row] if self._row is not None else []


class _RecordingConnection:
    """只记录 SQL/参数，不连库；用来校验真实仓储的语句形状。"""

    def __init__(self, row=None):
        self.calls: list[tuple[str, Any]] = []
        self._row = row

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def execute(self, sql, params=None):
        self.calls.append((sql, params))
        return _RecordingCursor(self._row)


class PostgresStoreSqlShapeTests(unittest.IsolatedAsyncioTestCase):
    async def test_configuration_failure_selects_status_after_update(self):
        # D5：updated CTE 必须 RETURNING status，否则 SQL 报“列 status 不存在”，
        # run 保持 queued、attempts 每 2s +1 后被僵尸清扫。
        connection = _RecordingConnection({"status": "failed"})
        store = PostgresRunStateStore(lambda: _async_value(connection))

        outcome = await store.fail_workbench_task_configuration(
            "tenant-a", str(uuid4()), "worker-a",
            error="BudgetExceeded: queue concurrency budget not configured: queue/project-x",
            lease_token=2,
        )

        self.assertEqual(outcome, "failed")
        sql, params = connection.calls[0]
        self.assertIn(
            "RETURNING tenant_id,run_id,task_id,created_by,last_error,status", sql,
        )
        self.assertTrue(sql.rstrip().endswith("SELECT status FROM updated"))
        self.assertEqual(
            params[0],
            "BudgetExceeded: queue concurrency budget not configured: queue/project-x",
        )

    async def test_claim_sql_parameters_follow_placeholder_order(self):
        # 僵尸清扫把通用原因写进 last_error 依赖第一个占位符；
        # 参数顺序错位会让 tenant 过滤条件变成文案、清扫永不命中。
        connection = _RecordingConnection()
        store = PostgresRunStateStore(lambda: _async_value(connection))

        rows = await store.claim_workbench_tasks(
            "worker-a", tenant_id="tenant-a", limit=7, lease_seconds=30,
        )

        self.assertEqual(rows, [])
        sql, params = connection.calls[0]
        self.assertEqual(sql.count("%s"), len(params))
        self.assertEqual(params[0], "运行已终止：重试次数已用尽，未能正常收尾")
        self.assertEqual(params[1], "tenant-a")
        self.assertEqual(params[3], "tenant-a")
        self.assertEqual(params[5], 7)
        self.assertEqual(params[6], "worker-a")
        self.assertEqual(params[7], 30)


async def _async_value(value):
    return value


if __name__ == "__main__":
    unittest.main()
