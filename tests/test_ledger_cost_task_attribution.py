"""P0-5：成本账按任务归因、游标分页与 Decimal 字符串。

不连 PostgreSQL：记录型连接校验 SQL/参数顺序，避免 ``task_id`` 继续被
固定写成 NULL，也避免成本查询退回 offset 分页。
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from agent_platform.quotas.postgres import PostgresQuotaStore
from agent_platform.quotas.service import UsageEvent
from agent_platform.runtime.workbench_tasks import _usage_cost

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)


class _Cursor:
    def __init__(self, row=None, rows=None):
        self._row = row
        self._rows = rows

    async def fetchone(self):
        return self._row

    async def fetchall(self):
        return list(self._rows or [])


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False


class _Connection:
    def __init__(self, *, row=None, rows=None):
        self.row = row
        self.rows = rows
        self.calls: list[tuple[str, tuple | None]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def transaction(self):
        return _Transaction()

    async def execute(self, sql, params=None):
        self.calls.append((" ".join(str(sql).split()), params))
        return _Cursor(self.row, self.rows)


def _store(connection: _Connection) -> PostgresQuotaStore:
    async def connect():
        return connection

    return PostgresQuotaStore(connect)


def _usage_row(**overrides):
    row = {
        "event_id": "11111111-1111-1111-1111-111111111111",
        "tenant_id": "tenant-a", "run_id": "22222222-2222-2222-2222-222222222222",
        "model_key": "model-a", "input_tokens": 10, "output_tokens": 5,
        "cost_usd": Decimal("0.12345678"), "occurred_at": NOW,
        "project_id": None, "agent_id": "agent-a", "task_id": "task-a",
        "tool_calls": 1, "runtime_ms": 100, "storage_bytes": 0,
        "price_card_version": None, "source": "provider_reported",
        "root_run_id": "22222222-2222-2222-2222-222222222222",
    }
    row.update(overrides)
    return row


class SettleTaskAttributionTests(unittest.IsolatedAsyncioTestCase):
    async def test_settle_passes_task_id_instead_of_null(self):
        connection = _Connection(row={"settled": True})
        event = UsageEvent(
            event_id="11111111-1111-1111-1111-111111111111",
            tenant_id="tenant-a", run_id="22222222-2222-2222-2222-222222222222",
            model_key="model-a", input_tokens=10, output_tokens=5,
            cost_usd=Decimal("0.1"), occurred_at=NOW, task_id="task-a",
        )

        await _store(connection).settle(
            "33333333-3333-3333-3333-333333333333", event,
        )

        sql, params = connection.calls[0]
        self.assertNotIn("NULL", sql)
        # 第 9 个位置对应 016 的 p_task_id。
        self.assertEqual(params[8], "task-a")


class CostPaginationTests(unittest.IsolatedAsyncioTestCase):
    async def test_list_usage_page_uses_keyset_cursor_and_limit_plus_one(self):
        rows = [_usage_row(event_id=f"00000000-0000-0000-0000-00000000000{i}") for i in range(3)]
        connection = _Connection(rows=rows)
        cursor = (NOW - timedelta(minutes=1), "00000000-0000-0000-0000-000000000000")

        page, has_more = await _store(connection).list_usage_page(
            "tenant-a", NOW - timedelta(days=1), NOW,
            task_id="task-a", cursor=cursor, limit=2,
        )

        self.assertTrue(has_more)
        self.assertEqual(len(page), 2)
        self.assertEqual(page[0].task_id, "task-a")
        sql, params = connection.calls[0]
        self.assertIn(
            "(occurred_at,recorded_at,event_id) > (%s::timestamptz,%s::timestamptz,%s::uuid)",
            sql,
        )
        self.assertIn("ORDER BY occurred_at,recorded_at,event_id", sql)
        self.assertNotIn("OFFSET", sql.upper())
        # 两元组是旧游标：只带 (occurred_at, event_id)，recorded_at 留空。
        self.assertEqual(params[-3:], (None, cursor[1], 3))

    async def test_invalid_cursor_is_rejected(self):
        with self.assertRaises(ValueError):
            await _store(_Connection()).list_usage_page(
                "tenant-a", NOW - timedelta(days=1), NOW,
                cursor=(NOW, ""),
            )


class CostSummaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_usage_summary_returns_decimal_string(self):
        connection = _Connection(row={
            "event_count": 2, "input_tokens": 30, "output_tokens": 12,
            "cost_usd": Decimal("1.23000000"), "tool_calls": 4, "runtime_ms": 900,
        })

        summary = await _store(connection).usage_summary(
            "tenant-a", NOW - timedelta(days=1), NOW,
        )

        self.assertEqual(summary["cost_usd"], "1.23000000")
        self.assertEqual(summary["event_count"], 2)
        self.assertIsInstance(summary["cost_usd"], str)


class TaskViewCostTests(unittest.TestCase):
    def test_task_view_cost_is_decimal_string(self):
        self.assertEqual(_usage_cost({"cost_usd": 0.1}), "0.1")
        self.assertEqual(_usage_cost({"estimated_cost_usd": "1.25"}), "1.25")
        self.assertIsNone(_usage_cost({"cost_usd": -1}))
        self.assertIsNone(_usage_cost(None))


class UsageEventValidationTests(unittest.TestCase):
    def test_blank_task_id_is_rejected(self):
        with self.assertRaises(ValueError):
            UsageEvent(
                event_id="e", tenant_id="t", run_id="r", model_key="m",
                input_tokens=1, output_tokens=1, cost_usd=Decimal("0"),
                occurred_at=NOW, task_id=" ",
            )


if __name__ == "__main__":
    unittest.main()
