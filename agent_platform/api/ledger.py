"""Unified read-only ledger stream: company cash book + Run cost book.

The two books stay physically separate and are never written through this
router: ``platform_finance_*`` (CNY, numeric(18,2)) is the only cash write path,
``platform_usage_ledger`` (USD, numeric(20,8)) is append-only cost telemetry.

Read model rules (architect contract):

* ``book`` is ``company``, ``cost`` or ``all``;
* ``occurred_at`` is always a UTC timestamp. Company entries use the business
  day at 00:00 Asia/Shanghai converted to UTC; cost entries use the real event
  time. Company items additionally carry ``entry_date``.
* every item carries ``book`` so clients never have to sniff field shapes;
* cursors are opaque tokens. Internal keys are company
  ``(entry_date, created_at, entry_id)``, cost
  ``(occurred_at, created_at, entry_id)`` and all
  ``(occurred_at, created_at, book, entry_id)``. ``created_at`` is the real
  intra-instant tiebreak (cost uses ``platform_usage_ledger.recorded_at``, which
  is ``now()`` and therefore non-decreasing, not a sequence); ``entry_id`` only
  breaks exact ties. Clients must not parse cursors.
* money is a fixed-width decimal string (company 2 places, cost 8 places).
"""
from __future__ import annotations

import inspect
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Protocol
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, Request

from agent_platform.api.public_contract import decode_cursor, encode_cursor
from agent_platform.finance.ledger import (
    FinanceLedgerError,
    FinanceNotFound,
)
from agent_platform.identity.models import Principal

READ_PERMISSION = "finance.read"
BOOKS = ("company", "cost", "all")
SHANGHAI = ZoneInfo("Asia/Shanghai")
COMPANY_SCALE = 2
COST_SCALE = 8


class CompanyLedgerReader(Protocol):
    async def list_entries(self, **kwargs: Any) -> tuple[list[Any], bool]: ...
    async def summary(self, **kwargs: Any) -> Any: ...


class CostLedgerReader(Protocol):
    async def list_usage_page(self, *args: Any, **kwargs: Any) -> tuple[list[Any], bool]: ...
    async def usage_summary(self, *args: Any, **kwargs: Any) -> dict[str, Any]: ...


class UnifiedLedgerReader(Protocol):
    async def list_entries(self, *args: Any, **kwargs: Any) -> tuple[list[dict[str, Any]], bool]: ...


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
        raise HTTPException(400, "book must be 'company', 'cost' or 'all'")
    return book


def _reject_client_tenant(request: Request) -> None:
    if "tenant_id" in request.query_params:
        raise HTTPException(400, "tenant_id is derived from the authenticated principal")


def _company_date(value: str | None, field: str) -> date | None:
    if value is None or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise HTTPException(400, f"{field} must be a YYYY-MM-DD date") from exc


def _aware_instant(value: str | None, field: str) -> datetime | None:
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


def _day_start(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=SHANGHAI).astimezone(timezone.utc)


def _company_occurred_at(value: date) -> datetime:
    return _day_start(value)


def _cost_range(
    date_from: str | None, date_to: str | None,
) -> tuple[datetime, datetime]:
    """Cost range; date-only bounds are cut at Asia/Shanghai midnight."""
    start: datetime | None
    end: datetime | None
    try:
        start_day = date.fromisoformat(date_from.strip()) if date_from and len(date_from.strip()) == 10 else None
        end_day = date.fromisoformat(date_to.strip()) if date_to and len(date_to.strip()) == 10 else None
    except ValueError as exc:
        raise HTTPException(400, "from/to must be YYYY-MM-DD or ISO-8601 timestamps") from exc
    start = _day_start(start_day) if start_day is not None else _aware_instant(date_from, "from")
    end = (
        _day_start(end_day + timedelta(days=1))
        if end_day is not None else _aware_instant(date_to, "to")
    )
    end = end or datetime.now(timezone.utc)
    start = start or (end - timedelta(days=30))
    if end <= start:
        raise HTTPException(400, "from must be earlier than to")
    return start, end


def _all_range(
    date_from: str | None, date_to: str | None,
) -> tuple[datetime | None, datetime | None]:
    if not date_from and not date_to:
        return None, None
    start, end = _cost_range(date_from or None, date_to or None)
    # _cost_range fills defaults; the all view only applies the bounds given.
    start_bound = start if date_from else None
    end_bound = end if date_to else None
    return start_bound, end_bound


def _range_json(date_from: Any, date_to: Any) -> dict[str, str | None]:
    def render(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.astimezone(timezone.utc).isoformat()
        return value.isoformat()

    return {"from": render(date_from), "to": render(date_to)}


def _money(value: Any, places: int) -> str:
    quantum = Decimal(1).scaleb(-places)
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise HTTPException(500, "ledger amount is not a decimal") from exc
    return format(amount.quantize(quantum), f".{places}f")


def _company_entry(entry: Any, tenant_id: str) -> dict[str, Any]:
    return {
        "book": "company",
        "tenant_id": tenant_id,
        "entry_id": entry.entry_id,
        "occurred_at": _company_occurred_at(entry.entry_date).isoformat(),
        "entry_date": entry.entry_date.isoformat(),
        "type": entry.entry_type,
        "amount": _money(entry.amount, COMPANY_SCALE),
        "currency": "CNY",
        "category": entry.category,
        "description": entry.description,
        "ledger_id": entry.ledger_id,
        "run_id": entry.run_id,
        "agent_id": entry.agent_id,
        "source": entry.source,
        "reverses_entry_id": entry.reverses_entry_id,
        "created_at": (
            entry.created_at.astimezone(timezone.utc).isoformat()
            if entry.created_at else None
        ),
    }


def _cost_entry(event: Any, tenant_id: str) -> dict[str, Any]:
    recorded = getattr(event, "recorded_at", None) or event.occurred_at
    return {
        "book": "cost",
        "tenant_id": tenant_id,
        "entry_id": event.event_id,
        "occurred_at": event.occurred_at.astimezone(timezone.utc).isoformat(),
        "created_at": recorded.astimezone(timezone.utc).isoformat(),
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


def _union_entry(row: dict[str, Any], tenant_id: str) -> dict[str, Any]:
    occurred = row["occurred_at"]
    if isinstance(occurred, datetime):
        occurred_text = occurred.astimezone(timezone.utc).isoformat()
    else:
        occurred_text = str(occurred)
    if row["book"] == "company":
        return {
            "book": "company",
            "tenant_id": tenant_id,
            "entry_id": row["entry_id"],
            "occurred_at": occurred_text,
            "entry_date": row["entry_date"].isoformat(),
            "type": row["entry_type"],
            "amount": _money(row["amount"], COMPANY_SCALE),
            "currency": "CNY",
            "category": row["category"],
            "description": row["description"],
            "ledger_id": row["ledger_id"],
            "run_id": row["run_id"],
            "agent_id": row["agent_id"],
            "source": row["source"],
            "reverses_entry_id": row["reverses_entry_id"],
            "created_at": (
                row["created_at"].astimezone(timezone.utc).isoformat()
                if row["created_at"] else None
            ),
        }
    return {
        "book": "cost",
        "tenant_id": tenant_id,
        "entry_id": row["entry_id"],
        "occurred_at": occurred_text,
        "created_at": (
            row["created_at"].astimezone(timezone.utc).isoformat()
            if row["created_at"] else occurred_text
        ),
        "currency": "USD",
        "cost_usd": _money(row["cost_usd"], COST_SCALE),
        "run_id": row["run_id"],
        "task_id": row["task_id"],
        "agent_id": row["agent_id"],
        "model_key": row["model_key"],
        "input_tokens": row["input_tokens"],
        "output_tokens": row["output_tokens"],
        "tool_calls": row["tool_calls"],
        "runtime_ms": row["runtime_ms"],
        "source": row["source"],
    }


def create_ledger_router(
    *,
    resolve_principal: Callable[[Request], Any],
    authorize: Callable[..., Any],
    company_ledger_resolver: Callable[[Principal], Any],
    cost_ledger_resolver: Callable[[Principal], Any],
    unified_ledger_resolver: Callable[[Principal], Any] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/platform/v1/ledger", tags=["ledger"])

    async def actor_and_books(request: Request, book: str):
        _reject_client_tenant(request)
        actor = await _principal(request, resolve_principal)
        await _permitted(authorize, actor)
        if book == "company":
            return actor, await _resolve(company_ledger_resolver, actor), None, None
        if book == "cost":
            return actor, None, await _resolve(cost_ledger_resolver, actor), None
        if unified_ledger_resolver is None:
            raise HTTPException(503, "unified ledger is not configured")
        return actor, None, None, await _resolve(unified_ledger_resolver, actor)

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
        actor, company, cost, unified = await actor_and_books(request, selected)
        decoded = _decode(cursor)
        if selected == "company":
            return await _company_entries(
                actor, company, decoded, date_from, date_to,
                entry_type, category, limit,
            )
        if selected == "cost":
            return await _cost_entries(
                actor, cost, decoded, date_from, date_to,
                run_id, model_key, task_id, limit,
            )
        return await _all_entries(
            actor, unified, decoded, date_from, date_to,
            entry_type, category, run_id, model_key, task_id, limit,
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
        if selected == "all":
            # 两本账币种不同，summary 不做跨币种求和。
            raise HTTPException(400, "summary requires book=company or book=cost")
        actor, company, cost, _unified = await actor_and_books(request, selected)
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
                "currency": "CNY",
                "tenant_id": actor.tenant_id,
                "range": _range_json(data.date_from, data.date_to),
                "income": _money(data.income, COMPANY_SCALE),
                "expense": _money(data.expense, COMPANY_SCALE),
                "net": _money(data.net, COMPANY_SCALE),
                "opening_balance": _money(data.opening_balance, COMPANY_SCALE),
                "closing_balance": _money(data.closing_balance, COMPANY_SCALE),
                "current_balance": _money(data.current_balance, COMPANY_SCALE),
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


def _cursor_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise HTTPException(400, f"cursor is missing {field}")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(400, "invalid pagination cursor") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise HTTPException(400, "invalid pagination cursor")
    return parsed.astimezone(timezone.utc)


def _cursor_date(value: Any, field: str) -> date:
    if not isinstance(value, str) or not value:
        raise HTTPException(400, f"cursor is missing {field}")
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
        if "entry_date" in decoded:
            cursor = (
                _cursor_date(decoded.get("entry_date"), "entry_date"),
                _cursor_datetime(decoded.get("created_at"), "created_at"),
                _require_id(decoded.get("entry_id")),
            )
        else:
            # 兼容旧 token：只有业务日和 entry_id。
            cursor = (
                _cursor_date(decoded.get("occurred_at"), "occurred_at"),
                _require_id(decoded.get("entry_id")),
            )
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
            "entry_date": last.entry_date.isoformat(),
            "created_at": (
                last.created_at.astimezone(timezone.utc).isoformat()
                if last.created_at else "1970-01-01T00:00:00+00:00"
            ),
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
        occurred = _cursor_datetime(decoded.get("occurred_at"), "occurred_at")
        entry_id = _require_id(decoded.get("entry_id"))
        if decoded.get("created_at"):
            cursor = (
                occurred,
                _cursor_datetime(decoded.get("created_at"), "created_at"),
                entry_id,
            )
        else:
            # 兼容旧 token：没有 created_at，按旧二元组键翻页。
            cursor = (occurred, entry_id)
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
        recorded = getattr(last, "recorded_at", None) or last.occurred_at
        next_cursor = encode_cursor({
            "occurred_at": last.occurred_at.astimezone(timezone.utc).isoformat(),
            "created_at": recorded.astimezone(timezone.utc).isoformat(),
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


async def _all_entries(
    actor: Principal, reader: Any, decoded: dict[str, Any] | None,
    date_from: str | None, date_to: str | None,
    entry_type: str | None, category: str | None,
    run_id: str | None, model_key: str | None, task_id: str | None,
    limit: int,
):
    start, end = _all_range(date_from, date_to)
    cursor = None
    if decoded is not None:
        book = decoded.get("book")
        if book not in ("company", "cost"):
            raise HTTPException(400, "invalid pagination cursor")
        occurred = _cursor_datetime(decoded.get("occurred_at"), "occurred_at")
        if "created_at" in decoded:
            created = _cursor_datetime(decoded.get("created_at"), "created_at")
        else:  # 兼容旧 token：没有 created_at 时退回 occurred_at
            created = occurred
        cursor = (occurred, created, book, _require_id(decoded.get("entry_id")))
    try:
        rows, has_more = await reader.list_entries(
            actor.tenant_id,
            occurred_from=start, occurred_to=end,
            entry_type=entry_type, category=_clean(category),
            run_id=_clean(run_id), model_key=_clean(model_key),
            task_id=_clean(task_id), cursor=cursor, limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    next_cursor = None
    if has_more and rows:
        last = rows[-1]
        next_cursor = encode_cursor({
            "occurred_at": last["occurred_at"].astimezone(timezone.utc).isoformat(),
            "created_at": (
                last["created_at"].astimezone(timezone.utc).isoformat()
                if last.get("created_at") else
                last["occurred_at"].astimezone(timezone.utc).isoformat()
            ),
            "book": last["book"],
            "entry_id": last["entry_id"],
        })
    return {
        "book": "all",
        "book_kind": "mixed",
        "currency": None,
        "tenant_id": actor.tenant_id,
        "items": [_union_entry(row, actor.tenant_id) for row in rows],
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


def _require_id(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise HTTPException(400, "invalid pagination cursor")
    return value
