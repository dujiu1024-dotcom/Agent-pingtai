"""Unified read-only ledger stream: company cash book + Run cost book.

The two books stay physically separate and are never written through this
router: ``platform_finance_*`` (CNY, numeric(18,2)) is the only cash write path,
``platform_usage_ledger`` (USD, numeric(20,8)) is append-only cost telemetry.
This API only reads, always derives the tenant from the authenticated
Principal, and paginates by a stable ``(occurred_at, entry_id)`` cursor.
"""
from __future__ import annotations

import inspect
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Protocol

from fastapi import APIRouter, HTTPException, Query, Request

from agent_platform.api.public_contract import decode_cursor, encode_cursor
from agent_platform.finance.ledger import (
    FinanceLedgerError,
    FinanceNotFound,
)
from agent_platform.identity.models import Principal

READ_PERMISSION = "finance.read"
BOOKS = ("company", "cost")
MONEY = Decimal("0.01")
COST_SCALE = Decimal("0.00000001")


class CompanyLedgerReader(Protocol):
    async def list_entries(self, **kwargs: Any) -> tuple[list[Any], bool]: ...
    async def summary(self, **kwargs: Any) -> Any: ...


class CostLedgerReader(Protocol):
    async def list_usage_page(self, *args: Any, **kwargs: Any) -> tuple[list[Any], bool]: ...
    async def usage_summary(self, *args: Any, **kwargs: Any) -> dict[str, Any]: ...


async def _principal(
    request: Request, resolver: Callable[[Request], Any] | None = None,
) -> Principal:
    if resolver is not None:
        value = resolver(request)
        if inspect.isawaitable(value):
            value = await value
        if isinstance(value, Principal):
            return value
    actor = getattr(request.state, "identity.principal", None)
    if actor is None:
        actor = getattr(getattr(request.state, "identity", None), "principal", None)
    if not isinstance(actor, Principal):
        raise HTTPException(401, "authenticated user required")
    return actor


async def _permitted(authorize: Callable[..., Any], actor: Principal) -> None:
    result = authorize(actor, READ_PERMISSION)
    if inspect.isawaitable(result):
        result = await result
    if not result:
        raise HTTPException(403, f"{READ_PERMISSION} permission required")


def _book(value: str) -> str:
    book = (value or "company").strip().lower()
    if book not in BOOKS:
        raise HTTPException(400, "book must be 'company' or 'cost'")
    return book


def _company_date(value: str | None, field: str) -> date | None:
    if value is None or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise HTTPException(400, f"{field} must be a YYYY-MM-DD date") from exc


def _cost_instant(value: str | None, field: str) -> datetime | None:
    if value is None or not value.strip():
        return None
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(400, f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise HTTPException(400, f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _cost_range(
    date_from: str | None, date_to: str | None,
) -> tuple[datetime, datetime]:
    end = _cost_instant(date_to, "to") or datetime.now(timezone.utc)
    start = _cost_instant(date_from, "from") or (end - timedelta(days=30))
    if end <= start:
        raise HTTPException(400, "from must be earlier than to")
    return start, end


def _range_json(date_from: Any, date_to: Any) -> dict[str, str | None]:
    def render(value: Any) -> str | None:
        if value is None:
            return None
        return value.isoformat()

    return {"from": render(date_from), "to": render(date_to)}


def _money(value: Any, scale: Decimal = MONEY) -> str:
    return format(Decimal(str(value)).quantize(scale), "f")


def _company_entry(entry: Any, tenant_id: str) -> dict[str, Any]:
    return {
        "book": "company",
        "tenant_id": tenant_id,
        "entry_id": entry.entry_id,
        "occurred_at": entry.entry_date.isoformat(),
        "type": entry.entry_type,
        "amount": _money(entry.amount),
        "currency": "CNY",
        "category": entry.category,
        "description": entry.description,
        "ledger_id": entry.ledger_id,
        "run_id": entry.run_id,
        "agent_id": entry.agent_id,
        "source": entry.source,
        "reverses_entry_id": entry.reverses_entry_id,
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
    }


def _cost_entry(event: Any, tenant_id: str) -> dict[str, Any]:
    return {
        "book": "cost",
        "tenant_id": tenant_id,
        "entry_id": event.event_id,
        "occurred_at": event.occurred_at.isoformat(),
        "currency": "USD",
        "cost_usd": _money(event.cost_usd, COST_SCALE),
        "run_id": event.run_id,
        "task_id": event.task_id,
        "project_id": event.project_id,
        "agent_id": event.agent_id,
        "model_key": event.model_key,
        "input_tokens": event.input_tokens,
        "output_tokens": event.output_tokens,
        "tool_calls": event.tool_calls,
        "runtime_ms": event.runtime_ms,
        "source": event.source,
    }


def create_ledger_router(
    *,
    resolve_principal: Callable[[Request], Any],
    authorize: Callable[..., Any],
    company_ledger_resolver: Callable[[Principal], Any],
    cost_ledger_resolver: Callable[[Principal], Any],
) -> APIRouter:
    router = APIRouter(prefix="/api/platform/v1/ledger", tags=["ledger"])

    async def actor_and_books(request: Request, book: str):
        actor = await _principal(request, resolve_principal)
        await _permitted(authorize, actor)
        if book == "company":
            return actor, await _resolve(company_ledger_resolver, actor), None
        return actor, None, await _resolve(cost_ledger_resolver, actor)

    @router.get("/entries")
    async def list_entries(
        request: Request,
        book: str = Query("company"),
        date_from: str | None = Query(None, alias="from"),
        date_to: str | None = Query(None, alias="to"),
        entry_type: str | None = Query(None, alias="type"),
        category: str | None = None,
        run_id: str | None = None,
        model_key: str | None = None,
        task_id: str | None = None,
        limit: int = Query(50, ge=1, le=200),
        cursor: str | None = None,
    ):
        selected = _book(book)
        actor, company, cost = await actor_and_books(request, selected)
        decoded = _decode(cursor)
        if selected == "company":
            return await _company_entries(
                actor, company, decoded, date_from, date_to,
                entry_type, category, limit,
            )
        return await _cost_entries(
            actor, cost, decoded, date_from, date_to,
            run_id, model_key, task_id, limit,
        )

    @router.get("/summary")
    async def summary(
        request: Request,
        book: str = Query("company"),
        date_from: str | None = Query(None, alias="from"),
        date_to: str | None = Query(None, alias="to"),
        run_id: str | None = None,
        model_key: str | None = None,
        task_id: str | None = None,
    ):
        selected = _book(book)
        actor, company, cost = await actor_and_books(request, selected)
        if selected == "company":
            start = _company_date(date_from, "from")
            end = _company_date(date_to, "to")
            try:
                data = await company.summary(
                    tenant_id=actor.tenant_id, date_from=start, date_to=end,
                )
            except FinanceNotFound as exc:
                raise HTTPException(404, str(exc)) from exc
            except (FinanceLedgerError, ValueError) as exc:
                raise HTTPException(400, str(exc)) from exc
            return {
                "book": "company",
                "book_kind": "cash",
                "currency": data.currency,
                "tenant_id": actor.tenant_id,
                "range": _range_json(data.date_from, data.date_to),
                "income": _money(data.income),
                "expense": _money(data.expense),
                "net": _money(data.net),
                "opening_balance": _money(data.opening_balance),
                "closing_balance": _money(data.closing_balance),
                "current_balance": _money(data.current_balance),
                "entry_count": data.entry_count,
                "proof_missing_count": data.proof_missing_count,
            }
        start, end = _cost_range(date_from, date_to)
        try:
            totals = await cost.usage_summary(
                actor.tenant_id, start, end,
                run_id=_clean(run_id), model_key=_clean(model_key),
                task_id=_clean(task_id),
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {
            "book": "cost",
            "book_kind": "cost",
            "currency": "USD",
            "tenant_id": actor.tenant_id,
            "range": _range_json(start, end),
            "event_count": totals["event_count"],
            "input_tokens": totals["input_tokens"],
            "output_tokens": totals["output_tokens"],
            "total_tokens": totals["input_tokens"] + totals["output_tokens"],
            "cost_usd": _money(totals["cost_usd"], COST_SCALE),
            "tool_calls": totals["tool_calls"],
            "runtime_ms": totals["runtime_ms"],
        }

    return router


async def _resolve(resolver: Callable[[Principal], Any], actor: Principal) -> Any:
    value = resolver(actor)
    if inspect.isawaitable(value):
        value = await value
    return value


def _decode(cursor: str | None) -> dict[str, Any] | None:
    try:
        return decode_cursor(cursor)
    except ValueError as exc:
        raise HTTPException(400, "invalid pagination cursor") from exc


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    return text or None


def _cursor_time(value: Any, label: str) -> Any:
    if not isinstance(value, str) or not value:
        raise HTTPException(400, f"cursor is missing {label}")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(400, "invalid pagination cursor") from exc


async def _company_entries(
    actor: Principal, service: Any, decoded: dict[str, Any] | None,
    date_from: str | None, date_to: str | None,
    entry_type: str | None, category: str | None, limit: int,
):
    cursor = None
    if decoded is not None:
        occurred = _cursor_time(decoded.get("occurred_at"), "occurred_at")
        entry_id = decoded.get("entry_id")
        if not isinstance(entry_id, str) or not entry_id:
            raise HTTPException(400, "cursor is missing entry_id")
        cursor = (occurred, entry_id)
    try:
        rows, has_more = await service.list_entries(
            tenant_id=actor.tenant_id,
            date_from=_company_date(date_from, "from"),
            date_to=_company_date(date_to, "to"),
            entry_type=entry_type, category=_clean(category),
            cursor=cursor, limit=limit,
        )
    except FinanceNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except (FinanceLedgerError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    next_cursor = None
    if has_more and rows:
        last = rows[-1]
        next_cursor = encode_cursor({
            "occurred_at": last.entry_date.isoformat(),
            "entry_id": last.entry_id,
        })
    return {
        "book": "company",
        "book_kind": "cash",
        "currency": "CNY",
        "tenant_id": actor.tenant_id,
        "items": [_company_entry(row, actor.tenant_id) for row in rows],
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


async def _cost_entries(
    actor: Principal, reader: Any, decoded: dict[str, Any] | None,
    date_from: str | None, date_to: str | None,
    run_id: str | None, model_key: str | None, task_id: str | None,
    limit: int,
):
    start, end = _cost_range(date_from, date_to)
    cursor = None
    if decoded is not None:
        occurred = decoded.get("occurred_at")
        entry_id = decoded.get("entry_id")
        if not isinstance(occurred, str) or not isinstance(entry_id, str) or not entry_id:
            raise HTTPException(400, "invalid pagination cursor")
        try:
            parsed = datetime.fromisoformat(occurred.replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(400, "invalid pagination cursor") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise HTTPException(400, "invalid pagination cursor")
        cursor = (parsed.astimezone(timezone.utc), entry_id)
    try:
        rows, has_more = await reader.list_usage_page(
            actor.tenant_id, start, end,
            run_id=_clean(run_id), model_key=_clean(model_key),
            task_id=_clean(task_id), cursor=cursor, limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    next_cursor = None
    if has_more and rows:
        last = rows[-1]
        next_cursor = encode_cursor({
            "occurred_at": last.occurred_at.isoformat(),
            "entry_id": last.event_id,
        })
    return {
        "book": "cost",
        "book_kind": "cost",
        "currency": "USD",
        "tenant_id": actor.tenant_id,
        "items": [_cost_entry(row, actor.tenant_id) for row in rows],
        "next_cursor": next_cursor,
        "has_more": has_more,
    }
