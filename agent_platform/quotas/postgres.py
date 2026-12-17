"""PostgreSQL adapter for the quota service."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Callable
from uuid import UUID, uuid4

from agent_platform.quotas.service import Budget, BudgetExceeded, QuotaReservation, UsageEvent

ConnectionFactory = Callable[[], Any]


class PostgresQuotaStore:
    """Shared multi-worker adapter; quota decisions execute in PostgreSQL transactions."""

    def __init__(self, connection_factory: ConnectionFactory) -> None:
        self._connection_factory = connection_factory

    @classmethod
    def from_dsn(cls, dsn: str) -> "PostgresQuotaStore":
        if not dsn:
            raise ValueError("PostgreSQL DSN is required")

        async def connect() -> Any:
            try:
                from psycopg import AsyncConnection
                from psycopg.rows import dict_row
            except ImportError as exc:
                raise RuntimeError("Install psycopg[binary] for quota storage") from exc
            return await AsyncConnection.connect(dsn, row_factory=dict_row)

        return cls(connect)

    async def put_budget(self, budget: Budget) -> None:
        connection = await self._connection_factory()
        async with connection:
            async with connection.transaction():
                await connection.execute(
                    """INSERT INTO platform_quota_budgets
                    (tenant_id,scope_type,scope_id,period_start,period_end,hard_tokens,
                     hard_cost_usd,hard_concurrency,soft_tokens,soft_cost_usd,
                     hard_input_tokens,hard_output_tokens,hard_context_window_tokens)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (tenant_id,scope_type,scope_id,period_start)
                    DO UPDATE SET period_end=EXCLUDED.period_end,
                    hard_tokens=EXCLUDED.hard_tokens,hard_cost_usd=EXCLUDED.hard_cost_usd,
                    hard_concurrency=EXCLUDED.hard_concurrency,soft_tokens=EXCLUDED.soft_tokens,
                    soft_cost_usd=EXCLUDED.soft_cost_usd,hard_input_tokens=EXCLUDED.hard_input_tokens,
                    hard_output_tokens=EXCLUDED.hard_output_tokens,
                    hard_context_window_tokens=EXCLUDED.hard_context_window_tokens,updated_at=now()""",
                    (budget.tenant_id,budget.scope_type,budget.scope_id,budget.period_start,
                     budget.period_end,budget.hard_tokens,budget.hard_cost_usd,
                     budget.hard_concurrency,budget.soft_tokens,budget.soft_cost_usd,
                     budget.hard_input_tokens,budget.hard_output_tokens,
                     budget.hard_context_window_tokens),
                )

    async def get_budget(self, tenant_id: str, scope_type: str, scope_id: str, now: datetime) -> Budget | None:
        connection = await self._connection_factory()
        async with connection:
            cursor = await connection.execute(
                """SELECT * FROM platform_quota_budgets
                WHERE tenant_id=%s AND scope_type=%s AND scope_id=%s
                AND period_start<=%s AND period_end>%s
                ORDER BY period_start DESC LIMIT 1""",
                (tenant_id,scope_type,scope_id,now,now),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return Budget(
            tenant_id=row["tenant_id"],scope_type=row["scope_type"],scope_id=row["scope_id"],
            period_start=row["period_start"],period_end=row["period_end"],
            hard_tokens=row["hard_tokens"],
            hard_cost_usd=Decimal(row["hard_cost_usd"]) if row["hard_cost_usd"] is not None else None,
            hard_concurrency=row["hard_concurrency"],soft_tokens=row["soft_tokens"],
            soft_cost_usd=Decimal(row["soft_cost_usd"]) if row["soft_cost_usd"] is not None else None,
            hard_input_tokens=row.get("hard_input_tokens"),
            hard_output_tokens=row.get("hard_output_tokens"),
            hard_context_window_tokens=row.get("hard_context_window_tokens"),
        )

    async def reserve(self, reservation: QuotaReservation) -> tuple[QuotaReservation, tuple[str, ...]]:
        connection = await self._connection_factory()
        async with connection:
            async with connection.transaction():
                # Idempotency for fallback retries: a prior candidate may have
                # reserved this run_id + scope but then failed; the partial unique
                # constraint only applies to status='active', so mark stale rows
                # as released instead of DELETE (DELETE would violate FK from
                # platform_usage_ledger if the prior candidate already recorded usage).
                await connection.execute(
                    """UPDATE platform_quota_reservations
                       SET status='released', settled_at=now()
                       WHERE status='active'
                         AND tenant_id=%s AND run_id=%s
                         AND scope_type=%s AND scope_id=%s""",
                    (reservation.tenant_id, UUID(reservation.run_id),
                     reservation.scope_type, reservation.scope_id),
                )
                try:
                    cursor = await connection.execute(
                        """SELECT warning_soft_tokens,warning_soft_cost
                        FROM platform_quota_reserve_split(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (UUID(reservation.reservation_id),reservation.tenant_id,UUID(reservation.run_id),
                         reservation.scope_type,reservation.scope_id,reservation.period_start,
                         reservation.reserved_tokens,reservation.reserved_cost_usd,
                         reservation.reserved_input_tokens,reservation.reserved_output_tokens,
                         UUID(reservation.root_run_id or reservation.run_id)),
                    )
                    row = await cursor.fetchone()
                except Exception as exc:
                    message = str(exc)
                    if any(reason in message for reason in (
                        "quota budget not configured", "hard token budget exceeded",
                        "hard cost budget exceeded", "concurrency quota exceeded",
                        "hard input token budget exceeded", "hard output token budget exceeded",
                    )):
                        raise BudgetExceeded(message) from exc
                    raise
        warnings = []
        if row["warning_soft_tokens"]:
            warnings.append("soft token budget exceeded")
        if row["warning_soft_cost"]:
            warnings.append("soft cost budget exceeded")
        return reservation, tuple(warnings)

    async def settle(self, reservation_id: str, event: UsageEvent) -> None:
        connection = await self._connection_factory()
        async with connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    """SELECT platform_quota_settle(
                    %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) AS settled""",
                    (UUID(reservation_id),UUID(event.event_id),event.model_key,event.input_tokens,
                     event.output_tokens,event.cost_usd,event.project_id,event.agent_id,event.task_id,
                     event.tool_calls,
                     event.runtime_ms,event.storage_bytes,event.price_card_version,event.source,event.occurred_at),
                )
                row = await cursor.fetchone()
                if not row["settled"]:
                    raise KeyError("active quota reservation not found or already settled")

    async def release(self, reservation_id: str) -> bool:
        connection = await self._connection_factory()
        async with connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    "SELECT platform_quota_release(%s) AS released",(UUID(reservation_id),)
                )
                row = await cursor.fetchone()
        return bool(row["released"])

    async def usage(self, tenant_id: str, scope_type: str, scope_id: str,
                    start: datetime, end: datetime) -> tuple[int, Decimal, int]:
        connection = await self._connection_factory()
        async with connection:
            cursor = await connection.execute(
                """SELECT COALESCE(SUM(u.input_tokens+u.output_tokens),0)
                  + COALESCE((SELECT SUM(r.reserved_tokens) FROM platform_quota_reservations r
                    WHERE r.tenant_id=%s AND r.scope_type=%s AND r.scope_id=%s
                    AND r.period_start=%s AND r.status='active'),0) AS tokens,
                COALESCE(SUM(u.cost_usd),0)
                  + COALESCE((SELECT SUM(r.reserved_cost_usd) FROM platform_quota_reservations r
                    WHERE r.tenant_id=%s AND r.scope_type=%s AND r.scope_id=%s
                    AND r.period_start=%s AND r.status='active'),0) AS cost,
                (SELECT COUNT(*) FROM platform_quota_reservations r
                 WHERE r.tenant_id=%s AND r.scope_type=%s AND r.scope_id=%s
                 AND r.period_start=%s AND r.status='active') AS concurrency
                FROM platform_usage_ledger u
                WHERE u.tenant_id=%s AND u.occurred_at>=%s AND u.occurred_at<%s
                AND ((%s='tenant' AND u.tenant_id=%s) OR (%s='model' AND u.model_key=%s)
                OR (%s='project' AND u.project_id=%s) OR (%s='agent' AND u.agent_id=%s)
                OR (%s='run' AND u.root_run_id=%s::uuid))""",
                (tenant_id,scope_type,scope_id,start,tenant_id,scope_type,scope_id,start,
                 tenant_id,scope_type,scope_id,start,tenant_id,start,end,
                 scope_type,scope_id,scope_type,scope_id,scope_type,scope_id,scope_type,scope_id,
                 scope_type,scope_id),
            )
            row = await cursor.fetchone()
        return int(row["tokens"]), Decimal(row["cost"]), int(row["concurrency"])


    async def reconcile_cost(
        self, tenant_id: str, start: datetime, end: datetime, *,
        source: str, actual_cost_usd: Decimal,
    ) -> dict[str, Any]:
        """Persist an idempotent tenant invoice reconciliation snapshot."""
        if not tenant_id or not source.strip() or len(source) > 128:
            raise ValueError("tenant_id and a source label of at most 128 characters are required")
        if start.tzinfo is None or end.tzinfo is None or end <= start:
            raise ValueError("reconciliation period must be ordered and timezone-aware")
        if not isinstance(actual_cost_usd, Decimal) or not actual_cost_usd.is_finite() or actual_cost_usd < 0:
            raise ValueError("actual_cost_usd must be a finite non-negative Decimal")
        connection = await self._connection_factory()
        async with connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    """SELECT COALESCE(SUM(cost_usd),0) AS estimated_cost_usd
                       FROM platform_usage_ledger
                       WHERE tenant_id=%s AND occurred_at >= %s AND occurred_at < %s""",
                    (tenant_id, start, end),
                )
                estimated = Decimal((await cursor.fetchone())["estimated_cost_usd"])
                reconciliation_id = uuid4()
                cursor = await connection.execute(
                    """INSERT INTO platform_usage_reconciliation
                       (reconciliation_id,tenant_id,period_start,period_end,source,
                        estimated_cost_usd,actual_cost_usd)
                       VALUES (%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (tenant_id,period_start,period_end,source) DO NOTHING
                       RETURNING reconciliation_id,estimated_cost_usd,actual_cost_usd,variance_usd""",
                    (reconciliation_id,tenant_id,start,end,source,estimated,actual_cost_usd),
                )
                row = await cursor.fetchone()
                if row is None:
                    cursor = await connection.execute(
                        """SELECT reconciliation_id,estimated_cost_usd,actual_cost_usd,variance_usd
                           FROM platform_usage_reconciliation
                           WHERE tenant_id=%s AND period_start=%s AND period_end=%s AND source=%s
                           FOR UPDATE""",
                        (tenant_id,start,end,source),
                    )
                    row = await cursor.fetchone()
                    if row is None:
                        raise RuntimeError("cost reconciliation record disappeared")
                    if Decimal(row["actual_cost_usd"]) != actual_cost_usd:
                        raise ValueError("this billing source and period were already reconciled with a different actual cost")
        return {
            "reconciliation_id": str(row["reconciliation_id"]),
            "tenant_id": tenant_id,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "source": source,
            "estimated_cost_usd": str(row["estimated_cost_usd"]),
            "actual_cost_usd": str(row["actual_cost_usd"]),
            "variance_usd": str(row["variance_usd"]),
        }

    async def list_usage(
        self, tenant_id: str, start: datetime, end: datetime, *,
        run_id: str | None = None, model_key: str | None = None, limit: int = 1000,
    ) -> list[UsageEvent]:
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("tenant_id is required")
        if (
            isinstance(limit, bool) or not isinstance(limit, int)
            or limit < 1 or limit > 10000
        ):
            raise ValueError("usage export limit must be an integer between 1 and 10000")
        if (
            not isinstance(start, datetime) or not isinstance(end, datetime)
            or start.tzinfo is None or end.tzinfo is None or end <= start
        ):
            raise ValueError("usage export range must be ordered and timezone-aware")
        if run_id is not None and (not isinstance(run_id, str) or not run_id.strip()):
            raise ValueError("run_id filter must be a non-empty string")
        if model_key is not None and (not isinstance(model_key, str) or not model_key.strip()):
            raise ValueError("model_key filter must be a non-empty string")
        connection = await self._connection_factory()
        async with connection:
            cursor = await connection.execute(
                """SELECT event_id,tenant_id,run_id,model_key,input_tokens,output_tokens,
                          cost_usd,occurred_at,project_id,agent_id,task_id,tool_calls,runtime_ms,
                          storage_bytes,price_card_version,source,root_run_id
                   FROM platform_usage_ledger
                   WHERE tenant_id=%s AND occurred_at >= %s AND occurred_at < %s
                     AND (%s::text IS NULL OR run_id=%s)
                     AND (%s::text IS NULL OR model_key=%s)
                   ORDER BY occurred_at,event_id LIMIT %s""",
                (tenant_id,start,end,run_id,run_id,model_key,model_key,limit),
            )
            rows = await cursor.fetchall()
        return [
            UsageEvent(
                event_id=str(row["event_id"]),tenant_id=row["tenant_id"],
                run_id=str(row["run_id"]),model_key=row["model_key"],
                input_tokens=row["input_tokens"],output_tokens=row["output_tokens"],
                cost_usd=Decimal(row["cost_usd"]),occurred_at=row["occurred_at"],
                project_id=row["project_id"],agent_id=row["agent_id"],
                task_id=row.get("task_id"),
                tool_calls=row["tool_calls"],runtime_ms=row["runtime_ms"],
                storage_bytes=row["storage_bytes"],price_card_version=row["price_card_version"],
                source=row["source"],root_run_id=str(row["root_run_id"]) if row["root_run_id"] else str(row["run_id"]),
            )
            for row in rows
        ]

    async def list_usage_page(
        self, tenant_id: str, start: datetime, end: datetime, *,
        run_id: str | None = None, model_key: str | None = None,
        task_id: str | None = None,
        cursor: tuple[datetime, str] | tuple[datetime, datetime, str] | None = None,
        limit: int = 100,
    ) -> tuple[list[UsageEvent], bool]:
        """Read the cost book with a stable keyset cursor.

        Current key is ``(occurred_at, recorded_at, event_id)``: ``recorded_at``
        is the append-only insert timestamp and is the real intra-second
        tiebreak, while ``event_id`` only breaks exact ties. The legacy
        ``(occurred_at, event_id)`` pair is still accepted and pages by that
        older key, so old tokens neither return an empty page nor repeat the
        cursor row. Offset pagination is deliberately not offered: usage rows
        are appended continuously, so an offset would silently skip entries.
        """
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("tenant_id is required")
        if (
            isinstance(limit, bool) or not isinstance(limit, int)
            or limit < 1 or limit > 200
        ):
            raise ValueError("limit must be an integer between 1 and 200")
        if (
            not isinstance(start, datetime) or not isinstance(end, datetime)
            or start.tzinfo is None or end.tzinfo is None or end <= start
        ):
            raise ValueError("usage range must be ordered and timezone-aware")
        for label, value in (("run_id", run_id), ("model_key", model_key), ("task_id", task_id)):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{label} filter must be a non-empty string")
        cursor_time = cursor_recorded = cursor_id = None
        cursor_clause = ""
        cursor_params: tuple[Any, ...] = ()
        if cursor is not None:
            valid: bool = (
                isinstance(cursor, tuple) and len(cursor) in (2, 3)
                and isinstance(cursor[0], datetime) and cursor[0].tzinfo is not None
                and isinstance(cursor[-1], str) and bool(cursor[-1].strip())
            )
            if valid and len(cursor) == 3:
                valid = isinstance(cursor[1], datetime) and cursor[1].tzinfo is not None
            if not valid:
                raise ValueError(
                    "cursor must be (occurred_at, recorded_at, event_id) "
                    "or the legacy (occurred_at, event_id) pair",
                )
            cursor_time, cursor_id = cursor[0], cursor[-1]
            if len(cursor) == 3:
                cursor_recorded = cursor[1]
        if cursor_recorded is None:
            # 旧二元组游标没有 recorded_at：按旧升序键翻页，否则
            # (a,b,c) > (t,NULL,id) 恒为 NULL 会直接返回空页；用 occurred_at
            # 顶替 recorded_at 又会把游标行本身再翻出来（recorded_at 更晚）。
            cursor_clause = (
                "AND (occurred_at,event_id) > (%s::timestamptz,%s::uuid) "
            )
            cursor_params = (cursor_time, cursor_id)
        else:
            cursor_clause = (
                "AND (occurred_at,recorded_at,event_id)"
                " > (%s::timestamptz,%s::timestamptz,%s::uuid) "
            )
            cursor_params = (cursor_time, cursor_recorded, cursor_id)
        connection = await self._connection_factory()
        async with connection:
            cursor_row = await connection.execute(
                """SELECT event_id,tenant_id,run_id,model_key,input_tokens,output_tokens,
                          cost_usd,occurred_at,project_id,agent_id,task_id,tool_calls,runtime_ms,
                          storage_bytes,price_card_version,source,root_run_id,recorded_at
                   FROM platform_usage_ledger
                   WHERE tenant_id=%s AND occurred_at >= %s AND occurred_at < %s
                     AND (%s::text IS NULL OR run_id=%s)
                     AND (%s::text IS NULL OR model_key=%s)
                     AND (%s::text IS NULL OR task_id=%s)
                   """
                + cursor_clause
                + "ORDER BY occurred_at,recorded_at,event_id LIMIT %s",
                (
                    tenant_id, start, end, run_id, run_id, model_key, model_key,
                    task_id, task_id, *cursor_params, limit + 1,
                ),
            )
            rows = await cursor_row.fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        return [
            UsageEvent(
                event_id=str(row["event_id"]),tenant_id=row["tenant_id"],
                run_id=str(row["run_id"]),model_key=row["model_key"],
                input_tokens=row["input_tokens"],output_tokens=row["output_tokens"],
                cost_usd=Decimal(row["cost_usd"]),occurred_at=row["occurred_at"],
                project_id=row["project_id"],agent_id=row["agent_id"],
                task_id=row.get("task_id"),
                tool_calls=row["tool_calls"],runtime_ms=row["runtime_ms"],
                storage_bytes=row["storage_bytes"],price_card_version=row["price_card_version"],
                source=row["source"],root_run_id=str(row["root_run_id"]) if row["root_run_id"] else str(row["run_id"]),
                recorded_at=row.get("recorded_at"),
            )
            for row in rows
        ], has_more

    async def usage_summary(
        self, tenant_id: str, start: datetime, end: datetime, *,
        run_id: str | None = None, model_key: str | None = None,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        """Aggregate the read-only cost book over an explicit time range."""
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("tenant_id is required")
        if (
            not isinstance(start, datetime) or not isinstance(end, datetime)
            or start.tzinfo is None or end.tzinfo is None or end <= start
        ):
            raise ValueError("usage range must be ordered and timezone-aware")
        for label, value in (("run_id", run_id), ("model_key", model_key), ("task_id", task_id)):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{label} filter must be a non-empty string")
        connection = await self._connection_factory()
        async with connection:
            cursor = await connection.execute(
                """SELECT COUNT(*) AS event_count,
                          COALESCE(SUM(input_tokens),0) AS input_tokens,
                          COALESCE(SUM(output_tokens),0) AS output_tokens,
                          COALESCE(SUM(cost_usd),0) AS cost_usd,
                          COALESCE(SUM(tool_calls),0) AS tool_calls,
                          COALESCE(SUM(runtime_ms),0) AS runtime_ms
                   FROM platform_usage_ledger
                   WHERE tenant_id=%s AND occurred_at >= %s AND occurred_at < %s
                     AND (%s::text IS NULL OR run_id=%s)
                     AND (%s::text IS NULL OR model_key=%s)
                     AND (%s::text IS NULL OR task_id=%s)""",
                (tenant_id, start, end, run_id, run_id, model_key, model_key, task_id, task_id),
            )
            row = await cursor.fetchone()
        return {
            "event_count": int(row["event_count"]),
            "input_tokens": int(row["input_tokens"]),
            "output_tokens": int(row["output_tokens"]),
            "cost_usd": str(Decimal(row["cost_usd"])),
            "tool_calls": int(row["tool_calls"]),
            "runtime_ms": int(row["runtime_ms"]),
        }


    async def heartbeat_reservation(
        self, reservation_id: str, *, lease_seconds: int = 300,
    ) -> bool:
        """Renew an active reservation lease; expired leases cannot be resurrected."""
        if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool):
            raise ValueError("lease_seconds must be an integer")
        if lease_seconds < 15 or lease_seconds > 3600:
            raise ValueError("lease_seconds must be between 15 and 3600")
        connection = await self._connection_factory()
        async with connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    "SELECT platform_quota_heartbeat(%s,%s) AS renewed",
                    (UUID(reservation_id), lease_seconds),
                )
                row = await cursor.fetchone()
        return bool(row["renewed"])

    async def expire_stale_reservations(self, *, limit: int = 500) -> int:
        """Release capacity held by crashed workers using bounded, concurrent-safe batches."""
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > 10000:
            raise ValueError("limit must be an integer between 1 and 10000")
        connection = await self._connection_factory()
        async with connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    "SELECT platform_quota_expire_stale(%s) AS expired", (limit,),
                )
                row = await cursor.fetchone()
        return int(row["expired"])
