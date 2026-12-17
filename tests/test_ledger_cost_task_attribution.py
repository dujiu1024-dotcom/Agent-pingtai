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


class _KeysetConnection(_Connection):
    """在内存里按 platform_usage_ledger 的 keyset 条件分页。

    按 SQL 里实际出现的游标子句判断当前是三元组还是旧二元组语义；没有游标
    子句时表示第一页。参数位次与实现完全一致。
    """

    # 参数顺序：tenant,start,end,run,run,model,model,task,task,
    #           [cursor_time,(cursor_recorded,),cursor_id,]limit
    _TENANT, _START, _END = 0, 1, 2
    _RUN, _MODEL, _TASK = 3, 5, 7

    def __init__(self, rows):
        super().__init__(rows=rows)
        self.stored = sorted(
            rows, key=lambda row: (row["occurred_at"], row["recorded_at"], row["event_id"]),
        )

    async def execute(self, sql, params=None):
        self.calls.append((" ".join(str(sql).split()), params))
        start, end = params[self._START], params[self._END]
        run_id, model_key, task_id = params[self._RUN], params[self._MODEL], params[self._TASK]
        legacy = "(occurred_at,event_id) >" in sql
        keyed = "(occurred_at,recorded_at,event_id) >" in sql
        limit = params[-1]
        cursor_time = cursor_recorded = cursor_id = None
        if legacy:
            cursor_time, cursor_id = params[-3], params[-2]
        elif keyed:
            cursor_time, cursor_recorded, cursor_id = params[-4], params[-3], params[-2]
        page = []
        for row in self.stored:
            if row["tenant_id"] != params[self._TENANT]:
                continue
            if not start <= row["occurred_at"] < end:
                continue
            if run_id is not None and row["run_id"] != run_id:
                continue
            if model_key is not None and row["model_key"] != model_key:
                continue
            if task_id is not None and row["task_id"] != task_id:
                continue
            if cursor_time is not None:
                if legacy:
                    if (row["occurred_at"], row["event_id"]) <= (cursor_time, cursor_id):
                        continue
                elif (row["occurred_at"], row["recorded_at"], row["event_id"]) <= (
                    cursor_time, cursor_recorded, cursor_id,
                ):
                    continue
            page.append(row)
        return _Cursor(rows=page[:limit])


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
        # 旧二元组游标按旧升序键翻页，既不返回空页，也不会把游标行再翻出来。
        self.assertIn("(occurred_at,event_id) > (%s::timestamptz,%s::uuid)", sql)
        self.assertIn("ORDER BY occurred_at,recorded_at,event_id", sql)
        self.assertNotIn("OFFSET", sql.upper())
        self.assertEqual(params[-3:], (cursor[0], cursor[1], 3))

    async def test_legacy_two_tuple_cursor_keeps_paging_in_full_order(self):
        rows = [
            _usage_row(
                event_id=f"00000000-0000-0000-0000-00000000000{i}",
                occurred_at=NOW + timedelta(minutes=i),
                recorded_at=NOW + timedelta(minutes=i, seconds=1),
            )
            for i in range(5)
        ]
        connection = _KeysetConnection(rows)
        store = _store(connection)
        full_order = [row["event_id"] for row in connection.stored]

        seen: list[str] = []
        cursor: tuple[datetime, str] | None = None
        for _ in range(len(rows) + 1):
            page, has_more = await store.list_usage_page(
                "tenant-a", NOW - timedelta(days=1), NOW + timedelta(days=1),
                task_id="task-a", cursor=cursor, limit=2,
            )
            seen.extend(event.event_id for event in page)
            if not has_more:
                break
            # 旧二元组游标：只带 (occurred_at, event_id)。
            cursor = (page[-1].occurred_at, page[-1].event_id)

        self.assertEqual(seen, full_order)

    async def test_three_tuple_cursor_keeps_paging_in_full_order(self):
        rows = [
            _usage_row(
                event_id=f"00000000-0000-0000-0000-00000000000{i}",
                occurred_at=NOW + timedelta(minutes=i),
                recorded_at=NOW + timedelta(minutes=i, seconds=1),
            )
            for i in range(5)
        ]
        connection = _KeysetConnection(rows)
        store = _store(connection)
        full_order = [row["event_id"] for row in connection.stored]

        seen: list[str] = []
        cursor: tuple[datetime, datetime, str] | None = None
        for _ in range(len(rows) + 1):
            page, has_more = await store.list_usage_page(
                "tenant-a", NOW - timedelta(days=1), NOW + timedelta(days=1),
                task_id="task-a", cursor=cursor, limit=2,
            )
            seen.extend(event.event_id for event in page)
            if not has_more:
                break
            cursor = (page[-1].occurred_at, page[-1].recorded_at, page[-1].event_id)

        self.assertEqual(seen, full_order)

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
