"""PostgreSQL adapter for the company finance ledger (migrations 111 + 114)."""
from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any, Callable

from agent_platform.finance.ledger import (
    COMPANY_FINANCE_LEDGER_KIND,
    MONEY,
    CategoryTotal,
    FinanceEntry,
    FinanceLedger,
    FinanceNotFound,
    FinanceSummaryData,
)

ConnectionFactory = Callable[[], Any]

_LEDGER_COLUMNS = """
    tenant_id, ledger_id, ledger_name, currency, opening_date,
    opening_balance, current_balance, ledger_kind, created_at, updated_at
"""

_ENTRY_COLUMNS = """
    e.tenant_id, e.entry_id::text AS entry_id, e.ledger_id, e.entry_date,
    e.type AS entry_type, e.amount, e.category, e.description,
    e.proof_file_id::text AS proof_file_id, e.run_id, e.agent_id,
    e.idempotency_key, e.reverses_entry_id::text AS reverses_entry_id,
    e.approval_id::text AS approval_id, e.source, e.recorded_by, e.created_at
"""


def _ledger(row: dict[str, Any]) -> FinanceLedger:
    return FinanceLedger(
        tenant_id=row["tenant_id"], ledger_id=row["ledger_id"],
        ledger_name=row["ledger_name"], currency=row["currency"],
        opening_date=row["opening_date"],
        opening_balance=Decimal(row["opening_balance"]),
        current_balance=Decimal(row["current_balance"]),
        ledger_kind=row.get("ledger_kind") or COMPANY_FINANCE_LEDGER_KIND,
        created_at=row.get("created_at"), updated_at=row.get("updated_at"),
    )


def _entry(row: dict[str, Any]) -> FinanceEntry:
    return FinanceEntry(
        tenant_id=row["tenant_id"], entry_id=row["entry_id"],
        ledger_id=row["ledger_id"], entry_date=row["entry_date"],
        entry_type=row["entry_type"], amount=Decimal(row["amount"]),
        category=row["category"], description=row.get("description"),
        proof_file_id=row.get("proof_file_id"), run_id=row.get("run_id"),
        agent_id=row.get("agent_id"), idempotency_key=row.get("idempotency_key"),
        reverses_entry_id=row.get("reverses_entry_id"),
        approval_id=row.get("approval_id"), source=row.get("source") or "manual",
        recorded_by=row.get("recorded_by"), created_at=row.get("created_at"),
        proof_filename=row.get("proof_filename"),
        balance_after=(
            Decimal(row["balance_after"]) if row.get("balance_after") is not None else None
        ),
    )


class PostgresFinanceLedgerRepository:
    """Tenant-scoped repository; the balance trigger in 111 remains the writer.

    The service never updates ``current_balance`` directly, so the trigger and
    the service cannot double count. Inserts lock the ledger row through the
    trigger's ``UPDATE``, which serialises concurrent balance changes.
    """

    def __init__(self, connection_factory: ConnectionFactory) -> None:
        self._connect = connection_factory

    async def create_ledger(self, ledger: FinanceLedger) -> tuple[FinanceLedger, bool]:
        connection = await self._connect()
        async with connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    f"""INSERT INTO platform_finance_ledger
                        (tenant_id, ledger_id, ledger_name, currency, opening_date,
                         opening_balance, current_balance, ledger_kind)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (tenant_id, ledger_id) DO NOTHING
                        RETURNING {_LEDGER_COLUMNS}""",
                    (
                        ledger.tenant_id, ledger.ledger_id, ledger.ledger_name,
                        ledger.currency, ledger.opening_date, ledger.opening_balance,
                        ledger.current_balance, ledger.ledger_kind,
                    ),
                )
                row = await cursor.fetchone()
                created = row is not None
                if row is None:
                    cursor = await connection.execute(
                        f"""SELECT {_LEDGER_COLUMNS} FROM platform_finance_ledger
                            WHERE tenant_id=%s AND ledger_id=%s""",
                        (ledger.tenant_id, ledger.ledger_id),
                    )
                    row = await cursor.fetchone()
        if row is None:
            raise FinanceNotFound(f"finance ledger '{ledger.ledger_id}' does not exist")
        return _ledger(row), created

    async def get_ledger(self, tenant_id: str, ledger_id: str) -> FinanceLedger | None:
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                f"""SELECT {_LEDGER_COLUMNS} FROM platform_finance_ledger
                    WHERE tenant_id=%s AND ledger_id=%s""",
                (tenant_id, ledger_id),
            )
            row = await cursor.fetchone()
        return _ledger(row) if row is not None else None

    async def list_ledgers(self, tenant_id: str) -> list[FinanceLedger]:
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                f"""SELECT {_LEDGER_COLUMNS} FROM platform_finance_ledger
                    WHERE tenant_id=%s ORDER BY ledger_id""",
                (tenant_id,),
            )
            rows = await cursor.fetchall()
        return [_ledger(row) for row in rows]

    async def find_entry_by_idempotency(
        self, tenant_id: str, ledger_id: str, idempotency_key: str,
    ) -> FinanceEntry | None:
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                f"""SELECT {_ENTRY_COLUMNS}, f.filename AS proof_filename
                    FROM platform_finance_entries e
                    LEFT JOIN platform_file_assets f
                      ON f.tenant_id = e.tenant_id AND f.asset_id = e.proof_file_id
                    WHERE e.tenant_id=%s AND e.ledger_id=%s AND e.idempotency_key=%s""",
                (tenant_id, ledger_id, idempotency_key),
            )
            row = await cursor.fetchone()
        return _entry(row) if row is not None else None

    async def get_entry(
        self, tenant_id: str, ledger_id: str, entry_id: str,
    ) -> FinanceEntry | None:
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                f"""SELECT {_ENTRY_COLUMNS}, f.filename AS proof_filename
                    FROM platform_finance_entries e
                    LEFT JOIN platform_file_assets f
                      ON f.tenant_id = e.tenant_id AND f.asset_id = e.proof_file_id
                    WHERE e.tenant_id=%s AND e.ledger_id=%s AND e.entry_id=%s::uuid""",
                (tenant_id, ledger_id, entry_id),
            )
            row = await cursor.fetchone()
        return _entry(row) if row is not None else None

    async def find_reversal(
        self, tenant_id: str, ledger_id: str, reverses_entry_id: str,
    ) -> FinanceEntry | None:
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                f"""SELECT {_ENTRY_COLUMNS}, f.filename AS proof_filename
                    FROM platform_finance_entries e
                    LEFT JOIN platform_file_assets f
                      ON f.tenant_id = e.tenant_id AND f.asset_id = e.proof_file_id
                    WHERE e.tenant_id=%s AND e.ledger_id=%s
                      AND e.reverses_entry_id=%s::uuid""",
                (tenant_id, ledger_id, reverses_entry_id),
            )
            row = await cursor.fetchone()
        return _entry(row) if row is not None else None

    async def available_proof_filename(self, tenant_id: str, asset_id: str) -> str | None:
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                """SELECT filename FROM platform_file_assets
                   WHERE tenant_id=%s AND asset_id=%s::uuid AND status='available'""",
                (tenant_id, asset_id),
            )
            row = await cursor.fetchone()
        return row["filename"] if row is not None else None

    async def insert_entry(self, entry: FinanceEntry) -> tuple[FinanceEntry, bool]:
        connection = await self._connect()
        try:
            async with connection:
                async with connection.transaction():
                    cursor = await connection.execute(
                        """SELECT current_balance FROM platform_finance_ledger
                           WHERE tenant_id=%s AND ledger_id=%s FOR UPDATE""",
                        (entry.tenant_id, entry.ledger_id),
                    )
                    if await cursor.fetchone() is None:
                        raise FinanceNotFound(
                            f"finance ledger '{entry.ledger_id}' does not exist"
                        )
                    cursor = await connection.execute(
                        """INSERT INTO platform_finance_entries
                           (tenant_id, entry_id, ledger_id, entry_date, type, amount,
                            category, description, run_id, agent_id, proof_file_id,
                            idempotency_key, reverses_entry_id, approval_id, source,
                            recorded_by)
                           VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s, %s, %s,
                                   %s::uuid, %s, %s::uuid, %s::uuid, %s, %s)
                           RETURNING entry_id::text, created_at""",
                        (
                            entry.tenant_id, entry.entry_id, entry.ledger_id,
                            entry.entry_date, entry.entry_type, entry.amount,
                            entry.category, entry.description, entry.run_id,
                            entry.agent_id, entry.proof_file_id, entry.idempotency_key,
                            entry.reverses_entry_id, entry.approval_id, entry.source,
                            entry.recorded_by,
                        ),
                    )
                    inserted = await cursor.fetchone()
                    cursor = await connection.execute(
                        """SELECT current_balance FROM platform_finance_ledger
                           WHERE tenant_id=%s AND ledger_id=%s""",
                        (entry.tenant_id, entry.ledger_id),
                    )
                    balance_row = await cursor.fetchone()
            filename = None
            if entry.proof_file_id:
                filename = await self.available_proof_filename(
                    entry.tenant_id, entry.proof_file_id,
                )
            return (
                replace(
                    entry, entry_id=inserted["entry_id"],
                    created_at=inserted["created_at"], proof_filename=filename,
                    balance_after=Decimal(balance_row["current_balance"]),
                ),
                False,
            )
        except Exception as exc:
            if getattr(exc, "sqlstate", None) != "23505":
                raise
            existing = None
            if entry.idempotency_key:
                existing = await self.find_entry_by_idempotency(
                    entry.tenant_id, entry.ledger_id, entry.idempotency_key,
                )
            if existing is None and entry.reverses_entry_id:
                existing = await self.find_reversal(
                    entry.tenant_id, entry.ledger_id, entry.reverses_entry_id,
                )
            if existing is None:
                raise
            return existing, True

    async def attach_proof(
        self, tenant_id: str, ledger_id: str, entry_id: str, proof_file_id: str,
    ) -> FinanceEntry | None:
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                """UPDATE platform_finance_entries
                   SET proof_file_id=%s::uuid
                   WHERE tenant_id=%s AND ledger_id=%s AND entry_id=%s::uuid
                     AND proof_file_id IS NULL
                   RETURNING entry_id::text""",
                (proof_file_id, tenant_id, ledger_id, entry_id),
            )
            updated = await cursor.fetchone()
        if updated is None:
            return None
        return await self.get_entry(tenant_id, ledger_id, entry_id)

    async def list_entries(
        self, tenant_id: str, ledger_id: str, *,
        date_from: date | None = None, date_to: date | None = None,
        entry_type: str | None = None, category: str | None = None,
        cursor: tuple[Any, ...] | None = None, limit: int = 50,
    ) -> tuple[list[FinanceEntry], bool]:
        order = "e.entry_date DESC, e.entry_id DESC"
        where = ["e.tenant_id=%s", "e.ledger_id=%s"]
        params: list[Any] = [tenant_id, ledger_id]
        if date_from is not None:
            where.append("e.entry_date >= %s")
            params.append(date_from)
        if date_to is not None:
            where.append("e.entry_date <= %s")
            params.append(date_to)
        if entry_type is not None:
            where.append("e.type=%s")
            params.append(entry_type)
        if category is not None:
            where.append("e.category=%s")
            params.append(category)
        if cursor is not None:
            if len(cursor) >= 3:
                where.append("(e.entry_date, e.created_at, e.entry_id) < (%s, %s, %s::uuid)")
                params.extend([cursor[0], cursor[1], cursor[2]])
                order = "e.entry_date DESC, e.created_at DESC, e.entry_id DESC"
            else:
                where.append("(e.entry_date, e.entry_id) < (%s, %s::uuid)")
                params.extend([cursor[0], cursor[1]])
        params.append(limit + 1)
        connection = await self._connect()
        async with connection:
            cursor_row = await connection.execute(
                f"""SELECT {_ENTRY_COLUMNS}, f.filename AS proof_filename
                    FROM platform_finance_entries e
                    LEFT JOIN platform_file_assets f
                      ON f.tenant_id = e.tenant_id AND f.asset_id = e.proof_file_id
                    WHERE {' AND '.join(where)}
                    ORDER BY {order}
                    LIMIT %s""",
                params,
            )
            rows = await cursor_row.fetchall()
        has_more = len(rows) > limit
        return [_entry(row) for row in rows[:limit]], has_more

    async def summary(
        self, tenant_id: str, ledger_id: str, *,
        date_from: date | None = None, date_to: date | None = None,
    ) -> FinanceSummaryData:
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                f"""SELECT {_LEDGER_COLUMNS} FROM platform_finance_ledger
                    WHERE tenant_id=%s AND ledger_id=%s""",
                (tenant_id, ledger_id),
            )
            ledger_row = await cursor.fetchone()
            if ledger_row is None:
                raise FinanceNotFound(f"finance ledger '{ledger_id}' does not exist")
            where = ["tenant_id=%s", "ledger_id=%s"]
            params: list[Any] = [tenant_id, ledger_id]
            if date_from is not None:
                where.append("entry_date >= %s")
                params.append(date_from)
            if date_to is not None:
                where.append("entry_date <= %s")
                params.append(date_to)
            cursor = await connection.execute(
                f"""SELECT
                      COALESCE(SUM(CASE WHEN type='income' THEN amount ELSE 0 END), 0) AS income,
                      COALESCE(SUM(CASE WHEN type='expense' THEN amount ELSE 0 END), 0) AS expense,
                      COUNT(*) AS entry_count,
                      COUNT(*) FILTER (WHERE proof_file_id IS NULL) AS proof_missing_count
                    FROM platform_finance_entries WHERE {' AND '.join(where)}""",
                params,
            )
            totals = await cursor.fetchone()
            cursor = await connection.execute(
                f"""SELECT category, type, SUM(amount) AS total
                    FROM platform_finance_entries WHERE {' AND '.join(where)}
                    GROUP BY category, type ORDER BY category, type""",
                params,
            )
            category_rows = await cursor.fetchall()
            before = Decimal("0.00")
            if date_from is not None:
                cursor = await connection.execute(
                    """SELECT COALESCE(SUM(CASE WHEN type='income' THEN amount ELSE -amount END), 0)
                              AS delta
                       FROM platform_finance_entries
                       WHERE tenant_id=%s AND ledger_id=%s AND entry_date < %s""",
                    (tenant_id, ledger_id, date_from),
                )
                before_row = await cursor.fetchone()
                before = Decimal(before_row["delta"])
        opening = Decimal(ledger_row["opening_balance"]) + before
        by_category = tuple(
            CategoryTotal(
                category=row["category"], entry_type=row["type"],
                amount=Decimal(row["total"]).quantize(MONEY),
            )
            for row in category_rows
        )
        return FinanceSummaryData(
            opening_balance=opening.quantize(MONEY),
            income=Decimal(totals["income"]).quantize(MONEY),
            expense=Decimal(totals["expense"]).quantize(MONEY),
            entry_count=int(totals["entry_count"]),
            proof_missing_count=int(totals["proof_missing_count"]),
            current_balance=Decimal(ledger_row["current_balance"]),
            by_category=by_category,
        )


__all__ = ["PostgresFinanceLedgerRepository"]
