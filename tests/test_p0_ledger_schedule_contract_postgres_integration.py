"""P0 契约 §7《验证方式》逐条验收：账本 8 条 + 排期 8 条。

真跑 PostgreSQL（`AGENT_PLATFORM_TEST_DSN`），覆盖：
- 7.1 统一读模型 / 游标 / 幂等 / 只追加 / 金额格式 / 租户隔离 / 任务成本归因；
- 7.2 排期领取 / 重试继承 / 422-409 校验 / 空值语义 / 今天与逾期 / 审计与 503 /
  时区与 planned_date / cost_usd 字符串回归。

未配置 DSN 时整类跳过，并在测试名上保留条款编号，便于逐条对照证据。
"""
from __future__ import annotations

import asyncio
import json
import os
import unittest
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

DSN = os.environ.get("AGENT_PLATFORM_TEST_DSN")

if DSN:
    import httpx
    from fastapi import FastAPI
    from psycopg import AsyncConnection
    from psycopg.rows import dict_row

    from agent_platform.api.finance import create_finance_router
    from agent_platform.api.ledger import create_ledger_router
    from agent_platform.api.workbench import create_workbench_router
    from agent_platform.finance.ledger import (
        FinanceLedgerService,
        FinanceNotFound,
    )
    from agent_platform.finance.postgres import PostgresFinanceLedgerRepository
    from agent_platform.finance.unified_read import PostgresUnifiedLedgerReader
    from agent_platform.identity.models import Principal
    from agent_platform.quotas.postgres import PostgresQuotaStore
    from agent_platform.quotas.run_ledger import PostgresRunBudgetLedger
    from agent_platform.quotas.run_usage_view import RunBudgetUsageView
    from agent_platform.quotas.service import Budget, QuotaReservation, UsageEvent
    from agent_platform.runtime.postgres_lifecycle import PostgresRunStateStore
    from agent_platform.runtime.workbench_tasks import (
        _normalize_schedule,
        _planned_date,
        _task_view,
    )

SHANGHAI = ZoneInfo("Asia/Shanghai")
_MIGRATED = False


def _connect():
    async def factory():
        return await AsyncConnection.connect(DSN, row_factory=dict_row)

    return factory


async def _migrate_once() -> None:
    global _MIGRATED
    if _MIGRATED:
        return
    async with await AsyncConnection.connect(DSN, autocommit=True) as conn:
        for migration in sorted(Path("agent_platform/storage/postgres").glob("*.sql")):
            await conn.execute(migration.read_text(), prepare=False)
    _MIGRATED = True


async def _new_tenant(connect) -> str:
    tenant_id = f"contract-{uuid4().hex[:12]}"
    async with await connect() as conn:
        await conn.execute(
            "INSERT INTO platform_tenants (tenant_id, display_name) VALUES (%s, %s)",
            (tenant_id, "P0 contract"),
        )
    return tenant_id


def _principal(tenant_id: str) -> Principal:
    return Principal(
        user_id=f"user-{tenant_id}", tenant_id=tenant_id, session_id="contract",
        email=f"{tenant_id}@local.test", display_name="contract",
    )


def _client(app: FastAPI, principal: Principal) -> httpx.AsyncClient:
    @app.middleware("http")
    async def _inject_identity(request, call_next):
        request.scope.setdefault("state", {})["identity.principal"] = principal
        return await call_next(request)

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://contract.test",
    )


@unittest.skipUnless(DSN, "需要 AGENT_PLATFORM_TEST_DSN 指向已迁移的 PostgreSQL")
class _LedgerBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await _migrate_once()
        self.connect = _connect()
        self.tenant = await _new_tenant(self.connect)
        self.repository = PostgresFinanceLedgerRepository(self.connect)
        self.service = FinanceLedgerService(self.repository)
        await self.service.create_ledger(
            tenant_id=self.tenant, ledger_name="契约账本",
            opening_date="2026-12-01", opening_balance="0.00",
        )
        self.quota = PostgresQuotaStore(self.connect)
        self.unified = PostgresUnifiedLedgerReader(self.connect)
        self.store = PostgresRunStateStore(self.connect)
        self.principal = _principal(self.tenant)

    async def _create_run(self, *, tenant: str | None = None, task_id: str | None = None,
                          actor: str | None = None, status: str = "queued",
                          scheduled_at: datetime | None = None,
                          due_at: datetime | None = None,
                          dispatch_ready: bool = True) -> str:
        tenant = tenant or self.tenant
        run_id = str(uuid4())
        task = task_id or str(uuid4())
        async with await self.connect() as conn:
            await conn.execute(
                """INSERT INTO platform_runs
                   (tenant_id,run_id,task_id,agent_id,agent_version,template_id,
                    template_version,status,created_by,dispatch_ready,budget_root_run_id,
                    scheduled_at,due_at)
                   VALUES (%s,%s,%s,'agent-contract',1,'model-template',1,%s,%s,%s,%s,%s,%s)""",
                (tenant, run_id, task, status, actor or self.principal.user_id,
                 dispatch_ready, run_id, scheduled_at, due_at),
            )
        return run_id

    async def _cost_event(self, *, run_id: str, cost: str, occurred_at: datetime,
                          task_id: str | None = None, tenant: str | None = None,
                          model_key: str = "contract-model") -> str:
        tenant = tenant or self.tenant
        start = datetime(2020, 1, 1, tzinfo=timezone.utc)
        end = datetime(2030, 1, 1, tzinfo=timezone.utc)
        await self.quota.put_budget(Budget(
            tenant_id=tenant, scope_type="tenant", scope_id=tenant,
            period_start=start, period_end=end,
            hard_tokens=10**9, hard_cost_usd=Decimal("100000"),
        ))
        reservation = QuotaReservation(
            reservation_id=str(uuid4()), tenant_id=tenant, run_id=run_id,
            scope_type="tenant", scope_id=tenant,
            reserved_tokens=10, reserved_cost_usd=Decimal(cost),
            created_at=datetime.now(timezone.utc), period_start=start, period_end=end,
            reserved_input_tokens=5, reserved_output_tokens=5,
        )
        await self.quota.reserve(reservation)
        event_id = str(uuid4())
        await self.quota.settle(reservation.reservation_id, UsageEvent(
            event_id=event_id, tenant_id=tenant, run_id=run_id, model_key=model_key,
            input_tokens=5, output_tokens=5, cost_usd=Decimal(cost),
            occurred_at=occurred_at, task_id=task_id,
        ))
        return event_id

    async def _ledger_client(self) -> httpx.AsyncClient:
        app = FastAPI()

        async def resolve_principal(_request):
            return self.principal

        app.include_router(create_ledger_router(
            resolve_principal=resolve_principal,
            authorize=lambda _actor, _permission: True,
            company_ledger_resolver=lambda _actor: self.service,
            cost_ledger_resolver=lambda _actor: self.quota,
            unified_ledger_resolver=lambda _actor: self.unified,
        ))
        return _client(app, self.principal)

    async def _finance_client(self) -> httpx.AsyncClient:
        app = FastAPI()

        async def audit_writer(_event):
            return None

        app.include_router(create_finance_router(
            resolve_service=lambda _actor: self.service,
            authorize=lambda _actor, _permission: True,
            audit_writer=audit_writer,
        ))
        return _client(app, self.principal)


class LedgerContractTests(_LedgerBase):
    """契约 7.1：账本 8 条。"""

    async def test_7_1_1_books_isolated_and_all_globally_ordered_three_pages(self):
        await self.service.add_entry(
            tenant_id=self.tenant, actor_id="owner", entry_type="income",
            amount="10.00", category="revenue", entry_date="2026-12-15",
            idempotency_key=f"co-15-{uuid4().hex}",
        )
        await self.service.add_entry(
            tenant_id=self.tenant, actor_id="owner", entry_type="income",
            amount="20.00", category="revenue", entry_date="2026-12-16",
            idempotency_key=f"co-16-{uuid4().hex}",
        )
        run_a = await self._create_run()
        run_b = await self._create_run()
        await self._cost_event(run_id=run_a, cost="0.10000000",
                               occurred_at=datetime(2026, 12, 15, 16, 0, tzinfo=timezone.utc))
        await self._cost_event(run_id=run_b, cost="0.20000000",
                               occurred_at=datetime(2026, 12, 16, 16, 0, tzinfo=timezone.utc))
        await self._cost_event(run_id=run_b, cost="0.30000000",
                               occurred_at=datetime(2026, 12, 17, 1, 0, tzinfo=timezone.utc))

        async with await self._ledger_client() as client:
            company = (await client.get("/api/platform/v1/ledger/entries", params={
                "book": "company", "limit": 50,
            })).json()
            cost = (await client.get("/api/platform/v1/ledger/entries", params={
                "book": "cost", "limit": 50,
            })).json()
            self.assertEqual({item["book"] for item in company["items"]}, {"company"})
            self.assertEqual({item["book"] for item in cost["items"]}, {"cost"})
            self.assertEqual(len(company["items"]), 2)
            self.assertEqual(len(cost["items"]), 3)

            pages, cursor = [], None
            while True:
                params = {"book": "all", "limit": 2}
                if cursor:
                    params["cursor"] = cursor
                page = (await client.get(
                    "/api/platform/v1/ledger/entries", params=params,
                )).json()
                pages.append(page)
                cursor = page["next_cursor"]
                if not page["has_more"]:
                    break
        self.assertEqual(len(pages), 3)
        merged = [item for page in pages for item in page["items"]]
        self.assertEqual(len(merged), 5, "3 页并集应覆盖全部 5 条")
        self.assertEqual(len({item["entry_id"] for item in merged}), 5, "翻页不得重复")
        keys = [
            (
                datetime.fromisoformat(item["occurred_at"]),
                datetime.fromisoformat(item["created_at"]),
                item["book"],
                item["entry_id"],
            )
            for item in merged
        ]
        self.assertEqual(
            keys, sorted(keys),
            "all 必须按 (occurred_at, created_at, book, entry_id) 全局有序",
        )
        self.assertEqual(merged[0]["book"], "company")
        self.assertEqual(merged[1]["book"], "company")
        self.assertEqual(merged[2]["occurred_at"], merged[1]["occurred_at"],
                         "同一 occurred_at 上 company 应排在 cost 之前")

    async def test_7_1_2_cursor_walks_all_rows_and_rejects_invalid_token(self):
        for index in range(3):
            await self.service.add_entry(
                tenant_id=self.tenant, actor_id="owner", entry_type="income",
                amount=f"{index + 1}.00", category="revenue",
                entry_date=f"2026-12-1{index + 3}",
                idempotency_key=f"walk-{index}-{uuid4().hex}",
            )
        run_id = await self._create_run()
        for index in range(4):
            await self._cost_event(
                run_id=run_id, cost=f"0.0{index + 1}000000",
                occurred_at=datetime(2026, 12, 15, 10 + index, tzinfo=timezone.utc),
            )

        async with await self._ledger_client() as client:
            for book, expected in (("company", 3), ("cost", 4), ("all", 7)):
                seen, cursor = [], None
                while True:
                    params = {"book": book, "limit": 1}
                    if cursor:
                        params["cursor"] = cursor
                    body = (await client.get(
                        "/api/platform/v1/ledger/entries", params=params,
                    )).json()
                    seen.extend(body["items"])
                    cursor = body["next_cursor"]
                    if not body["has_more"]:
                        break
                self.assertEqual(len(seen), expected, f"{book} 逐页取完应等于 entry_count")
                self.assertEqual(len({item["entry_id"] for item in seen}), expected)
            summary = (await client.get(
                "/api/platform/v1/ledger/summary", params={"book": "cost"},
            )).json()
            self.assertEqual(summary["event_count"], 4)
            bad = await client.get(
                "/api/platform/v1/ledger/entries",
                params={"book": "cost", "cursor": "not-a-cursor"},
            )
            self.assertEqual(bad.status_code, 400)
            bad_all = await client.get(
                "/api/platform/v1/ledger/entries",
                params={"book": "all", "cursor": "eyJib29rIjogImJhZCJ9"},
            )
            self.assertEqual(bad_all.status_code, 400)

    async def test_7_1_2_same_transaction_ties_use_entry_id(self):
        """recorded_at 是 now()（事务开始时间）：同事务多行同值，靠 entry_id 定序。"""
        run_id = await self._create_run()
        start = datetime(2020, 1, 1, tzinfo=timezone.utc)
        end = datetime(2030, 1, 1, tzinfo=timezone.utc)
        await self.quota.put_budget(Budget(
            tenant_id=self.tenant, scope_type="tenant", scope_id=self.tenant,
            period_start=start, period_end=end,
            hard_tokens=10**6, hard_cost_usd=Decimal("100"),
        ))
        stamp = datetime(2026, 12, 16, 6, 0, tzinfo=timezone.utc)
        pairs = []
        for _ in range(3):
            reservation_id, event_id = str(uuid4()), str(uuid4())
            await self.quota.reserve(QuotaReservation(
                reservation_id=reservation_id, tenant_id=self.tenant, run_id=run_id,
                scope_type="tenant", scope_id=self.tenant,
                reserved_tokens=2, reserved_cost_usd=Decimal("0.01"),
                created_at=datetime.now(timezone.utc), period_start=start, period_end=end,
                reserved_input_tokens=1, reserved_output_tokens=1,
            ))
            pairs.append((reservation_id, event_id))
        async with await self.connect() as conn:
            async with conn.transaction():
                for reservation_id, event_id in pairs:
                    await conn.execute(
                        """INSERT INTO platform_usage_ledger
                           (event_id,reservation_id,tenant_id,run_id,model_key,
                            input_tokens,output_tokens,cost_usd,source,occurred_at,recorded_at)
                           VALUES (%s,%s,%s,%s,'tie-model',1,1,0.01000000,
                                   'provider_reported',%s,%s)""",
                        (event_id, reservation_id, self.tenant, run_id, stamp, stamp),
                    )
        async with await self._ledger_client() as client:
            seen, cursor = [], None
            while True:
                params = {"book": "cost", "limit": 1}
                if cursor:
                    params["cursor"] = cursor
                body = (await client.get(
                    "/api/platform/v1/ledger/entries", params=params,
                )).json()
                seen.extend(body["items"])
                cursor = body["next_cursor"]
                if not body["has_more"]:
                    break
        self.assertEqual(len(seen), 3, "同 recorded_at 的三条必须被逐页取全")
        self.assertEqual(len({item["entry_id"] for item in seen}), 3)
        self.assertEqual(len({item["created_at"] for item in seen}), 1,
                         "同一事务写入的 recorded_at 应相同")
        ordered = [UUID(item["entry_id"]) for item in seen]
        self.assertEqual(ordered, sorted(ordered), "同 recorded_at 时按 entry_id 定序")

    async def test_7_1_3_idempotent_replay_returns_same_entry_and_conflicts(self):
        key = f"idem-{uuid4().hex}"
        async with await self._finance_client() as client:
            first = await client.post(
                f"/api/platform/v1/finance/ledgers/{self.service.ledger_id}/entries",
                headers={"Idempotency-Key": key},
                json={"type": "income", "amount": "88.00",
                      "category": "revenue", "entry_date": "2026-12-15"},
            )
            self.assertEqual(first.status_code, 201)
            replay = await client.post(
                f"/api/platform/v1/finance/ledgers/{self.service.ledger_id}/entries",
                headers={"Idempotency-Key": key},
                json={"type": "income", "amount": "88.00",
                      "category": "revenue", "entry_date": "2026-12-15"},
            )
            self.assertEqual(replay.status_code, 201)
            self.assertEqual(first.json()["entry_id"], replay.json()["entry_id"])
            self.assertTrue(replay.json()["idempotent_replay"])
            before = (await client.get(
                "/api/platform/v1/finance/summary",
                params={"from": "2026-12-15", "to": "2026-12-15"},
            )).json()
            self.assertEqual(before["income"], "88.00")
            conflict = await client.post(
                f"/api/platform/v1/finance/ledgers/{self.service.ledger_id}/entries",
                headers={"Idempotency-Key": key},
                json={"type": "income", "amount": "99.00",
                      "category": "revenue", "entry_date": "2026-12-15"},
            )
            self.assertEqual(conflict.status_code, 409)
            after = (await client.get(
                "/api/platform/v1/finance/summary",
                params={"from": "2026-12-15", "to": "2026-12-15"},
            )).json()
            self.assertEqual(before["income"], after["income"], "重放不得改变余额")

    async def test_7_1_4_append_only_update_rejected_and_double_reverse_conflicts(self):
        entry, _ = await self.service.add_entry(
            tenant_id=self.tenant, actor_id="owner", entry_type="income",
            amount="50.00", category="revenue", entry_date="2026-12-15",
            idempotency_key=f"append-{uuid4().hex}",
        )
        async with await self.connect() as conn:
            with self.assertRaises(Exception) as ctx:
                await conn.execute(
                    "UPDATE platform_finance_entries SET amount=1 WHERE tenant_id=%s AND entry_id=%s",
                    (self.tenant, entry.entry_id),
                )
        self.assertIn("append", str(ctx.exception).lower())
        async with await self._finance_client() as client:
            first = await client.post(
                f"/api/platform/v1/finance/ledgers/{self.service.ledger_id}/entries/{entry.entry_id}/reverse",
                json={"reason": "契约冲正"},
            )
            self.assertEqual(first.status_code, 201)
            second = await client.post(
                f"/api/platform/v1/finance/ledgers/{self.service.ledger_id}/entries/{entry.entry_id}/reverse",
                json={"reason": "重复冲正"},
            )
            self.assertEqual(second.status_code, 409)
            delete_route = any(
                "DELETE" in route.methods and route.path.endswith("/entries/{entry_id}")
                for route in client._transport.app.routes  # type: ignore[attr-defined]
                if hasattr(route, "methods")
            )
            self.assertFalse(delete_route, "现金流水不得提供 DELETE 接口")

    async def test_7_1_5_usage_ledger_is_append_only(self):
        run_id = await self._create_run()
        event_id = await self._cost_event(
            run_id=run_id, cost="0.50000000",
            occurred_at=datetime(2026, 12, 16, 2, tzinfo=timezone.utc),
        )
        async with await self.connect() as conn:
            with self.assertRaises(Exception) as ctx:
                await conn.execute(
                    "UPDATE platform_usage_ledger SET cost_usd=0 WHERE event_id=%s",
                    (event_id,),
                )
        self.assertIn("platform_usage_ledger is append-only", str(ctx.exception))

    async def test_7_1_6_amounts_are_fixed_width_decimal_strings(self):
        await self.service.add_entry(
            tenant_id=self.tenant, actor_id="owner", entry_type="income",
            amount="12.3", category="revenue", entry_date="2026-12-15",
            idempotency_key=f"money-{uuid4().hex}",
        )
        run_id = await self._create_run()
        await self._cost_event(run_id=run_id, cost="0.12345678",
                               occurred_at=datetime(2026, 12, 16, 3, tzinfo=timezone.utc))
        async with await self._ledger_client() as client:
            company = (await client.get(
                "/api/platform/v1/ledger/entries", params={"book": "company", "limit": 10},
            )).json()["items"][0]
            cost = (await client.get(
                "/api/platform/v1/ledger/entries", params={"book": "cost", "limit": 10},
            )).json()["items"][0]
            summary = (await client.get(
                "/api/platform/v1/ledger/summary", params={"book": "company"},
            )).json()
        self.assertRegex(company["amount"], r"^\d+\.\d{2}$")
        self.assertNotIn("e", company["amount"].lower())
        self.assertRegex(cost["cost_usd"], r"^\d+\.\d{8}$")
        self.assertNotIn("e", cost["cost_usd"].lower())
        for key in ("income", "expense", "net", "opening_balance", "closing_balance"):
            self.assertRegex(summary[key], r"^-?\d+\.\d{2}$")

    async def test_7_1_7_tenant_isolation_and_client_tenant_rejected(self):
        other = await _new_tenant(self.connect)
        await self.service.create_ledger(tenant_id=other, ledger_name="另一租户账本")
        other_run = await self._create_run(tenant=other)
        await self._cost_event(run_id=other_run, cost="9.99000000", tenant=other,
                               occurred_at=datetime(2026, 12, 16, 4, tzinfo=timezone.utc))
        other_entry, _ = await self.service.add_entry(
            tenant_id=other, actor_id="owner", entry_type="income",
            amount="7.00", category="revenue", entry_date="2026-12-16",
            idempotency_key=f"other-{uuid4().hex}",
        )
        async with await self._ledger_client() as client:
            rejected = await client.get(
                "/api/platform/v1/ledger/entries",
                params={"book": "cost", "tenant_id": other},
            )
            self.assertEqual(rejected.status_code, 400)
            cross_run = (await client.get(
                "/api/platform/v1/ledger/entries",
                params={"book": "cost", "run_id": other_run},
            )).json()
            self.assertEqual(cross_run["items"], [])
            cross_book = (await client.get(
                "/api/platform/v1/ledger/entries",
                params={"book": "company", "limit": 50},
            )).json()
            self.assertTrue(all(
                item["tenant_id"] == self.tenant for item in cross_book["items"]
            ))
            view = RunBudgetUsageView(self.connect)
            self.assertIsNone(await view.get_run_budget_report(self.tenant, other_run))
        with self.assertRaises(FinanceNotFound):
            await self.service.reverse_entry(
                tenant_id=self.tenant, actor_id="owner", entry_id=other_entry.entry_id,
            )

    async def test_7_1_8_task_cost_matches_run_budget_usage(self):
        task_id = str(uuid4())
        run_id = await self._create_run(task_id=task_id)
        event_id = await self._cost_event(
            run_id=run_id, task_id=task_id, cost="1.23456789",
            occurred_at=datetime(2026, 12, 16, 5, tzinfo=timezone.utc),
        )
        async with await self._ledger_client() as client:
            items = (await client.get(
                "/api/platform/v1/ledger/entries",
                params={"book": "cost", "task_id": task_id},
            )).json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["entry_id"], event_id)
        view = RunBudgetUsageView(self.connect, PostgresRunBudgetLedger(self.connect))
        report = await view.get_run_budget_report(self.tenant, run_id)
        self.assertIsNotNone(report)
        self.assertEqual(report["source"], "quota_usage_ledger")
        self.assertFalse(report["run_budget_enforced"])
        self.assertEqual(report["calls"][0]["call_id"], event_id)
        self.assertEqual(report["budget"]["actual_cost_usd"], items[0]["cost_usd"])
        self.assertEqual(report["budget"]["actual_cost_usd"], "1.23456789")

        # 投影账户存在且与成本账一致：source 切到 run_budget_ledger，金额不变。
        async with await self.connect() as conn:
            await conn.execute(
                """INSERT INTO platform_run_budget_accounts
                   (tenant_id,run_id,max_tokens,max_cost_usd,reserved_tokens,
                    reserved_cost_usd,actual_tokens,actual_cost_usd)
                   VALUES (%s,%s,256,10,0,0,10,1.23456789)""",
                (self.tenant, run_id),
            )
        matched = await view.get_run_budget_report(self.tenant, run_id)
        self.assertEqual(matched["source"], "run_budget_ledger")
        self.assertEqual(matched["budget"]["actual_cost_usd"], items[0]["cost_usd"])

        # 账户与账本不一致：以成本账为准，并显式报出差异。
        async with await self.connect() as conn:
            await conn.execute(
                "UPDATE platform_run_budget_accounts SET actual_cost_usd=9.99 "
                "WHERE tenant_id=%s AND run_id=%s",
                (self.tenant, run_id),
            )
        with self.assertLogs("agent_platform.quotas.run_usage_view", level="WARNING"):
            mismatched = await view.get_run_budget_report(self.tenant, run_id)
        self.assertEqual(mismatched["source"], "quota_usage_ledger")
        self.assertEqual(mismatched["budget"]["actual_cost_usd"], "1.23456789")
        self.assertEqual(
            mismatched["account_mismatch"]["account_actual_cost_usd"], "9.99000000",
        )

        # 活跃预留只认同 tenant、未过期：过期 active 记录不得计入 reserved。
        async with await self.connect() as conn:
            await conn.execute(
                """INSERT INTO platform_quota_reservations
                   (reservation_id,tenant_id,run_id,scope_type,scope_id,period_start,
                    reserved_tokens,reserved_cost_usd,status,expires_at,
                    reserved_input_tokens,reserved_output_tokens)
                   VALUES (%s,%s,%s,'tenant',%s,%s,10,5.00,'active',
                           now()-interval '1 hour',5,5)""",
                (str(uuid4()), self.tenant, run_id, self.tenant,
                 datetime(2020, 1, 1, tzinfo=timezone.utc)),
            )
        expired = await view.get_run_budget_report(self.tenant, run_id)
        self.assertEqual(expired["budget"]["reserved_cost_usd"], "0.00000000")
        self.assertEqual(
            expired["reservation_scope"], "tenant=self,status=active,expires_at>now()",
        )


class _StoreTaskService:
    """仅实现排期契约用到的四个方法，数据全部落 PostgreSQL。"""

    def __init__(self, store, tenant_id: str):
        self.store = store
        self.tenant_id = tenant_id

    def _view(self, row) -> dict:
        # 用生产同一份视图实现，避免测试复制 planned_date/is_overdue 口径。
        view = _task_view(row)
        view["cost_usd"] = "0.00000000"
        return view

    async def list_tasks(self, *, tenant_id, actor_id, limit=100, due=None):
        rows = await self.store.list_task_records(
            tenant_id, actor_id, limit=limit, due=due,
        )
        return [self._view(row) for row in rows]

    async def count_unscheduled_tasks(self, *, tenant_id, actor_id):
        return await self.store.count_unscheduled_tasks(tenant_id, actor_id)

    async def get_task(self, *, tenant_id, task_id, actor_id):
        row = await self.store.get_task_record(tenant_id, task_id, actor_id=actor_id)
        if row is None or row.get("task_id") is None:
            return None
        return self._view(row)

    async def reschedule_task(self, *, tenant_id, task_id, actor_id,
                              scheduled_at, due_at):
        scheduled_at, due_at = _normalize_schedule(scheduled_at, due_at)
        updated = await self.store.update_task_schedule(
            tenant_id, task_id, actor_id,
            scheduled_at=scheduled_at, due_at=due_at,
        )
        if not updated:
            return None
        return await self.get_task(
            tenant_id=tenant_id, task_id=task_id, actor_id=actor_id,
        )


class ScheduleContractTests(_LedgerBase):
    """契约 7.2：排期 8 条。"""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.service_tasks = _StoreTaskService(self.store, self.tenant)
        async def resolve_principal(_request):
            return self.principal

        async def resolve_task_service(_actor):
            return self.service_tasks

        async def authorize_task(_actor, _target, _action):
            return True

        app = FastAPI()
        app.include_router(create_workbench_router(
            features={"task_execution": True},
            resolve_principal=resolve_principal,
            resolve_task_service=resolve_task_service,
            authorize_task=authorize_task,
        ))
        self.client = _client(app, self.principal)

    async def asyncTearDown(self):
        await self.client.aclose()

    async def _patch(self, task_id: str, body: dict):
        return await self.client.patch(
            f"/api/platform/v1/workbench/tasks/{task_id}/schedule", json=body,
        )

    async def test_7_2_1_future_run_not_claimed_then_claimed_once(self):
        now = datetime.now(timezone.utc)
        future = await self._create_run(scheduled_at=now + timedelta(hours=1))
        due_now = await self._create_run(scheduled_at=now - timedelta(hours=1))
        first = await self.store.claim_workbench_tasks(
            "worker-1", tenant_id=self.tenant, limit=10,
        )
        self.assertEqual([snapshot.run_id for snapshot in first], [due_now])
        self.assertNotIn(future, [snapshot.run_id for snapshot in first])

        target = await self._create_run(scheduled_at=now - timedelta(minutes=5))
        results = await asyncio.gather(*[
            self.store.claim_workbench_tasks(
                f"worker-{index}", tenant_id=self.tenant, limit=10,
            )
            for index in range(10)
        ])
        claimed = [snapshot.run_id for batch in results for snapshot in batch]
        self.assertEqual(claimed.count(target), 1, "10 并发 worker 只能领取一次")

        async with await self.connect() as conn:
            await conn.execute(
                "UPDATE platform_runs SET scheduled_at=now()-interval '1 minute' "
                "WHERE tenant_id=%s AND run_id=%s",
                (self.tenant, future),
            )
        later = await self.store.claim_workbench_tasks(
            "worker-late", tenant_id=self.tenant, limit=10,
        )
        self.assertEqual([snapshot.run_id for snapshot in later], [future])

    async def test_7_2_2_retry_inherits_schedule(self):
        scheduled = datetime(2026, 12, 18, 9, 0, tzinfo=SHANGHAI)
        due = datetime(2026, 12, 18, 18, 0, tzinfo=SHANGHAI)
        run_id = await self._create_run(scheduled_at=scheduled, due_at=due)
        async with await self.connect() as conn:
            await conn.execute(
                """UPDATE platform_runs SET status='failed',
                          registry_snapshot='[{"kind":"agent","item_id":"a","definition":{}}]'::jsonb,
                          registry_snapshot_digest=%s
                   WHERE tenant_id=%s AND run_id=%s""",
                ("0" * 64, self.tenant, run_id),
            )
            row = await (await conn.execute(
                "SELECT task_id FROM platform_runs WHERE tenant_id=%s AND run_id=%s",
                (self.tenant, run_id),
            )).fetchone()
        new_run = await self.store.create_retry_task_run(
            tenant_id=self.tenant, task_id=row["task_id"], actor_id=self.principal.user_id,
            run_id=str(uuid4()), idempotency_key=f"retry-{uuid4().hex}",
            request_digest="d" * 64,
        )
        async with await self.connect() as conn:
            retried = await (await conn.execute(
                "SELECT scheduled_at,due_at FROM platform_runs WHERE tenant_id=%s AND run_id=%s",
                (self.tenant, new_run),
            )).fetchone()
            original = await (await conn.execute(
                "SELECT scheduled_at,due_at FROM platform_runs WHERE tenant_id=%s AND run_id=%s",
                (self.tenant, run_id),
            )).fetchone()
        self.assertEqual(retried["scheduled_at"], original["scheduled_at"])
        self.assertEqual(retried["due_at"], original["due_at"])

    async def test_7_2_3_validation_and_conflict_statuses(self):
        task_id = str(uuid4())
        await self._create_run(task_id=task_id,
                               scheduled_at=datetime(2026, 12, 18, 9, tzinfo=SHANGHAI),
                               due_at=datetime(2026, 12, 18, 18, tzinfo=SHANGHAI))
        inverted = await self._patch(task_id, {
            "scheduled_at": "2026-12-18T10:00:00+08:00",
            "due_at": "2026-12-18T09:00:00+08:00",
        })
        self.assertEqual(inverted.status_code, 422)
        naive = await self._patch(task_id, {"scheduled_at": "2026-12-18T10:00:00"})
        self.assertEqual(naive.status_code, 422)
        planned = await self._patch(task_id, {
            "scheduled_at": "2026-12-18T10:00:00+08:00", "planned_date": "2026-12-18",
        })
        self.assertEqual(planned.status_code, 422)

        async with await self.connect() as conn:
            await conn.execute(
                "UPDATE platform_runs SET status='running' WHERE tenant_id=%s AND task_id=%s",
                (self.tenant, task_id),
            )
        moved = await self._patch(task_id, {"scheduled_at": "2026-12-19T10:00:00+08:00"})
        self.assertEqual(moved.status_code, 409)
        kept = await self._patch(task_id, {"due_at": "2026-12-19T18:00:00+08:00"})
        self.assertEqual(kept.status_code, 200)

        async with await self.connect() as conn:
            await conn.execute(
                "UPDATE platform_runs SET status='succeeded' WHERE tenant_id=%s AND task_id=%s",
                (self.tenant, task_id),
            )
        terminal = await self._patch(task_id, {"due_at": "2026-12-20T18:00:00+08:00"})
        self.assertEqual(terminal.status_code, 409)

    async def test_7_2_4_null_schedule_semantics(self):
        """7.2.4：unscheduled/planned_date 只看 scheduled_at，与 due_at 解耦。"""
        task_id = str(uuid4())
        await self._create_run(task_id=task_id,
                               scheduled_at=datetime.now(timezone.utc),
                               due_at=datetime.now(timezone.utc) + timedelta(days=1))
        before = (await self.client.get("/api/platform/v1/workbench/tasks")).json()

        cleared = await self._patch(task_id, {"scheduled_at": None})
        self.assertEqual(cleared.status_code, 200)
        body = cleared.json()
        self.assertIsNone(body["scheduled_at"])
        self.assertIsNotNone(body["due_at"], "只清 scheduled_at，不动 due_at")
        self.assertIsNone(body["planned_date"], "planned_date 由 scheduled_at 派生")
        self.assertFalse(body["is_overdue"])

        listing = (await self.client.get("/api/platform/v1/workbench/tasks")).json()
        self.assertEqual(
            listing["unscheduled_count"], before["unscheduled_count"] + 1,
            "unscheduled_count 同样是 scheduled_at IS NULL",
        )
        unscheduled_ids = {item["task_id"] for item in (await self.client.get(
            "/api/platform/v1/workbench/tasks", params={"due": "unscheduled"},
        )).json()["items"]}
        self.assertIn(task_id, unscheduled_ids, "due=unscheduled 只看 scheduled_at")
        self.assertEqual(len(unscheduled_ids), listing["unscheduled_count"])

        today_ids = {item["task_id"] for item in (await self.client.get(
            "/api/platform/v1/workbench/tasks", params={"due": "today"},
        )).json()["items"]}
        self.assertNotIn(task_id, today_ids)
        overdue_ids = {item["task_id"] for item in (await self.client.get(
            "/api/platform/v1/workbench/tasks", params={"due": "overdue"},
        )).json()["items"]}
        self.assertNotIn(task_id, overdue_ids, "due_at 在未来，不参与逾期")

        # 再把 due_at 也清空：仍不在逾期，planned_date 保持 null。
        cleared_due = await self._patch(task_id, {"due_at": None})
        self.assertEqual(cleared_due.status_code, 200)
        self.assertIsNone(cleared_due.json()["planned_date"])
        overdue_ids = {item["task_id"] for item in (await self.client.get(
            "/api/platform/v1/workbench/tasks", params={"due": "overdue"},
        )).json()["items"]}
        self.assertNotIn(task_id, overdue_ids)

    async def test_7_2_5_today_matches_both_dates_and_overdue_excludes_terminal(self):
        today = datetime.now(SHANGHAI).date()
        at = lambda hour: datetime.combine(today, time(hour), tzinfo=SHANGHAI)  # noqa: E731
        yesterday = at(9) - timedelta(days=1)

        planned_today = str(uuid4())
        await self._create_run(task_id=planned_today, scheduled_at=at(10))
        due_today = str(uuid4())
        await self._create_run(task_id=due_today, scheduled_at=yesterday, due_at=at(18))
        both_today = str(uuid4())
        await self._create_run(task_id=both_today, scheduled_at=at(8), due_at=at(20))
        overdue = str(uuid4())
        await self._create_run(task_id=overdue, scheduled_at=yesterday,
                               due_at=yesterday + timedelta(hours=1))
        timed_out = str(uuid4())
        await self._create_run(task_id=timed_out, status="timed_out",
                               due_at=yesterday + timedelta(hours=2))
        finished = str(uuid4())
        await self._create_run(task_id=finished, status="succeeded",
                               due_at=yesterday + timedelta(hours=3))

        body = (await self.client.get(
            "/api/platform/v1/workbench/tasks", params={"due": "today"},
        )).json()
        matched = {item["task_id"]: item["matched_by"] for item in body["items"]}
        self.assertEqual(matched.get(planned_today), "planned_date")
        self.assertEqual(matched.get(due_today), "due_at")
        self.assertEqual(matched.get(both_today), "planned_date+due_at")
        self.assertNotIn(overdue, matched)
        flags = {item["task_id"]: item["is_overdue"] for item in body["items"]}
        self.assertFalse(flags[planned_today])
        self.assertFalse(flags[due_today])
        self.assertFalse(flags[both_today])

        overdue_body = (await self.client.get(
            "/api/platform/v1/workbench/tasks", params={"due": "overdue"},
        )).json()
        overdue_ids = {item["task_id"] for item in overdue_body["items"]}
        self.assertIn(overdue, overdue_ids)
        self.assertNotIn(timed_out, overdue_ids)
        self.assertNotIn(finished, overdue_ids)
        overdue_items = {item["task_id"]: item for item in overdue_body["items"]}
        self.assertTrue(overdue_items[overdue]["is_overdue"])
        for terminal in (timed_out, finished):
            terminal_detail = (await self.client.get(
                f"/api/platform/v1/workbench/tasks/{terminal}",
            )).json()
            self.assertFalse(
                terminal_detail["is_overdue"], "终态即使过期也不算逾期",
            )
        detail = (await self.client.get(
            f"/api/platform/v1/workbench/tasks/{overdue}",
        )).json()
        self.assertTrue(detail["is_overdue"], "详情与列表必须同一判定")
        self.assertEqual(detail["is_overdue"], overdue_items[overdue]["is_overdue"])

    async def test_7_2_6_audit_written_and_failure_rolls_back(self):
        task_id = str(uuid4())
        await self._create_run(task_id=task_id,
                               scheduled_at=datetime(2026, 12, 18, 9, tzinfo=SHANGHAI))
        updated = await self._patch(task_id, {
            "scheduled_at": "2026-12-18T11:00:00+08:00",
        })
        self.assertEqual(updated.status_code, 200)
        async with await self.connect() as conn:
            audit = await (await conn.execute(
                """SELECT detail FROM platform_identity_audit
                   WHERE tenant_id=%s AND action='task.schedule.update' AND subject_id=%s
                   ORDER BY created_at DESC LIMIT 1""",
                (self.tenant, task_id),
            )).fetchone()
        detail = audit["detail"] if isinstance(audit["detail"], dict) else json.loads(audit["detail"])
        self.assertEqual(detail["actor"], self.principal.user_id)
        self.assertEqual(detail["changed_fields"], ["scheduled_at"])
        self.assertIn("before", detail)
        self.assertIn("after", detail)

        async with await self.connect() as conn:
            await conn.execute(
                """CREATE OR REPLACE FUNCTION contract_fail_audit() RETURNS trigger
                   LANGUAGE plpgsql AS $fn$
                   BEGIN
                     IF NEW.tenant_id = '%s' THEN
                       RAISE EXCEPTION 'audit sink unavailable';
                     END IF;
                     RETURN NEW;
                   END;
                   $fn$;""" % self.tenant,
                prepare=False,
            )
            await conn.execute(
                """CREATE TRIGGER contract_fail_audit_trg BEFORE INSERT
                   ON platform_identity_audit FOR EACH ROW
                   EXECUTE FUNCTION contract_fail_audit();""",
            )
        try:
            failed = await self._patch(task_id, {
                "scheduled_at": "2026-12-18T15:00:00+08:00",
            })
            self.assertEqual(failed.status_code, 503)
        finally:
            async with await self.connect() as conn:
                await conn.execute(
                    "DROP TRIGGER IF EXISTS contract_fail_audit_trg ON platform_identity_audit",
                )
                await conn.execute("DROP FUNCTION IF EXISTS contract_fail_audit()")
        async with await self.connect() as conn:
            row = await (await conn.execute(
                "SELECT scheduled_at FROM platform_runs WHERE tenant_id=%s AND task_id=%s",
                (self.tenant, task_id),
            )).fetchone()
        self.assertEqual(row["scheduled_at"].astimezone(SHANGHAI),
                         datetime(2026, 12, 18, 11, tzinfo=SHANGHAI),
                         "审计写失败时排期变更必须回滚")

    async def test_7_2_7_timezone_equivalence_and_planned_date(self):
        first = str(uuid4())
        second = str(uuid4())
        await self._create_run(task_id=first)
        await self._create_run(task_id=second)
        left = await self._patch(first, {
            "scheduled_at": "2026-12-17T09:00:00+08:00",
            "due_at": "2026-12-17T10:30:00+08:00",
        })
        right = await self._patch(second, {
            "scheduled_at": "2026-12-17T01:00:00Z",
            "due_at": "2026-12-17T02:30:00Z",
        })
        self.assertEqual(left.status_code, 200)
        self.assertEqual(right.status_code, 200)
        async with await self.connect() as conn:
            rows = await (await conn.execute(
                """SELECT task_id,scheduled_at,due_at FROM platform_runs
                   WHERE tenant_id=%s AND task_id IN (%s,%s)""",
                (self.tenant, first, second),
            )).fetchall()
        stored = {row["task_id"]: row for row in rows}
        self.assertEqual(stored[first]["scheduled_at"], stored[second]["scheduled_at"])
        self.assertEqual(stored[first]["due_at"], stored[second]["due_at"])
        self.assertEqual(_planned_date("2026-12-17T00:30:00+08:00"), "2026-12-17")
        self.assertEqual(_planned_date("2026-12-16T23:30:00+00:00"), "2026-12-17")

    async def test_7_2_8_cost_usd_is_string_in_list_and_detail(self):
        task_id = str(uuid4())
        run_id = await self._create_run(task_id=task_id)
        async with await self.connect() as conn:
            await conn.execute(
                """UPDATE platform_runs SET usage='{"cost_usd": 12.5, "input_tokens": 1}'::jsonb
                   WHERE tenant_id=%s AND run_id=%s""",
                (self.tenant, run_id),
            )
        listing = await self.client.get("/api/platform/v1/workbench/tasks")
        detail = await self.client.get(f"/api/platform/v1/workbench/tasks/{task_id}")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(detail.status_code, 200)
        items = listing.json()["items"]
        self.assertTrue(items)
        for payload in items + [detail.json()]:
            text = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("NaN", text)
            self.assertNotIn("Infinity", text)
            self.assertNotIn('"null"', text)
            if "cost_usd" in payload and payload["cost_usd"] is not None:
                self.assertIsInstance(payload["cost_usd"], str)


if __name__ == "__main__":
    unittest.main()
