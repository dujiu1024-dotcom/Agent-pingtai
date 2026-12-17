"""Read-only union of the company cash book and the Run cost ledger.

Only ``book=all`` needs this adapter: the two physical tables have different
keys and units, so merging them in the application would break keyset
pagination. PostgreSQL does the union and ordering; the API never writes here.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

DEFAULT_LEDGER_ID = "main"


class PostgresUnifiedLedgerReader:
    def __init__(
        self, connection_factory: Callable[[], Any], *,
        ledger_id: str = DEFAULT_LEDGER_ID,
    ) -> None:
        self._connect = connection_factory
        self._ledger_id = ledger_id

    async def list_entries(
        self,
        tenant_id: str,
        *,
        occurred_from: datetime | None = None,
        occurred_to: datetime | None = None,
        entry_type: str | None = None,
        category: str | None = None,
        run_id: str | None = None,
        model_key: str | None = None,
        task_id: str | None = None,
        cursor: tuple[datetime, datetime, str, str] | None = None,
        limit: int = 50,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Union both books ordered by ``(occurred_at, created_at, book, entry_id)``.

        ``created_at`` is the real monotonic tiebreak inside the same instant:
        company rows use ``platform_finance_entries.created_at``, cost rows use
        ``platform_usage_ledger.recorded_at`` (append-only insert time). Note
        ``recorded_at`` is ``now()``, i.e. transaction start time: rows written in
        one transaction share it, so it is only non-decreasing, never a sequence.
        Exact ties are ordered by ``entry_id`` (byte order of the uuid).
        """
        if not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        params: list[Any] = [
            tenant_id, self._ledger_id, occurred_from, occurred_from,
            occurred_to, occurred_to,
            tenant_id, occurred_from, occurred_from, occurred_to, occurred_to,
        ]
        sql = """
        WITH source AS (
            SELECT 'company'::text AS book,
                   e.entry_id::text AS entry_id,
                   (e.entry_date::timestamp AT TIME ZONE 'Asia/Shanghai') AS occurred_at,
                   e.entry_date AS entry_date,
                   e.type AS entry_type,
                   e.amount AS amount,
                   e.category AS category,
                   e.description AS description,
                   e.run_id::text AS run_id,
                   e.agent_id AS agent_id,
                   e.ledger_id AS ledger_id,
                   e.source AS source,
                   e.reverses_entry_id::text AS reverses_entry_id,
                   e.created_at AS created_at,
                   NULL::text AS task_id,
                   NULL::text AS model_key,
                   NULL::bigint AS input_tokens,
                   NULL::bigint AS output_tokens,
                   NULL::integer AS tool_calls,
                   NULL::bigint AS runtime_ms,
                   NULL::numeric AS cost_usd
              FROM platform_finance_entries e
             WHERE e.tenant_id=%s AND e.ledger_id=%s
               AND (%s::timestamptz IS NULL
                    OR (e.entry_date::timestamp AT TIME ZONE 'Asia/Shanghai') >= %s::timestamptz)
               AND (%s::timestamptz IS NULL
                    OR (e.entry_date::timestamp AT TIME ZONE 'Asia/Shanghai') < %s::timestamptz)
            UNION ALL
            SELECT 'cost'::text,
                   l.event_id::text,
                   l.occurred_at,
                   NULL::date,
                   NULL::text,
                   NULL::numeric,
                   NULL::text,
                   NULL::text,
                   l.run_id::text,
                   l.agent_id,
                   NULL::text,
                   l.source,
                   NULL::text,
                   l.recorded_at,
                   l.task_id,
                   l.model_key,
                   l.input_tokens,
                   l.output_tokens,
                   l.tool_calls,
                   l.runtime_ms,
                   l.cost_usd
              FROM platform_usage_ledger l
             WHERE l.tenant_id=%s
               AND (%s::timestamptz IS NULL OR l.occurred_at >= %s::timestamptz)
               AND (%s::timestamptz IS NULL OR l.occurred_at < %s::timestamptz)
        )
        SELECT * FROM source
         WHERE (%s::text IS NULL OR book='cost' OR entry_type=%s)
           AND (%s::text IS NULL OR book='cost' OR category=%s)
           AND (%s::text IS NULL OR book='company' OR run_id=%s)
           AND (%s::text IS NULL OR book='company' OR model_key=%s)
           AND (%s::text IS NULL OR book='company' OR task_id=%s)
        """
        params.extend([
            entry_type, entry_type,
            category, category,
            run_id, run_id,
            model_key, model_key,
            task_id, task_id,
        ])
        if cursor is not None:
            sql += """
               AND (occurred_at, created_at, book, entry_id) > (%s::timestamptz, %s::timestamptz, %s, %s)
            """
            params.extend([cursor[0], cursor[1], cursor[2], cursor[3]])
        sql += " ORDER BY occurred_at ASC, created_at ASC, book ASC, entry_id ASC LIMIT %s"
        params.append(limit + 1)

        connection = await self._connect()
        async with connection:
            cursor_row = await connection.execute(sql, tuple(params))
            rows = await cursor_row.fetchall()
        has_more = len(rows) > limit
        return [dict(row) for row in rows[:limit]], has_more
