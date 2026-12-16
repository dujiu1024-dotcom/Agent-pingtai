"""Authenticated company finance ledger API.

Company cash book only. Run cost (model usage, quota cost) is exposed by the
cost centre and must never be mixed into these routes.
"""
from __future__ import annotations

import inspect
from datetime import date, datetime
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from agent_platform.api.public_contract import decode_cursor, encode_cursor
from agent_platform.approval.policy import RiskLevel
from agent_platform.finance.ledger import (
    COMPANY_FINANCE_LEDGER_KIND,
    FINANCE_APPROVAL_ACTION,
    SUPPORTED_CURRENCY,
    FinanceApprovalRequired,
    FinanceConflict,
    FinanceEntry,
    FinanceLedger,
    FinanceLedgerError,
    FinanceNotFound,
    FinanceSummary,
    FinanceValidationError,
    approval_parameters,
    finance_approval_resource,
    normalize_entry_input,
)
from agent_platform.identity.models import Principal

READ_PERMISSION = "finance.read"
WRITE_PERMISSION = "finance.write"


def _principal(request: Request) -> Principal:
    actor = getattr(request.state, "identity.principal", None)
    if actor is None:
        actor = getattr(getattr(request.state, "identity", None), "principal", None)
    if not isinstance(actor, Principal):
        raise HTTPException(401, "authenticated user required")
    return actor


def _money(value: Any) -> str:
    return f"{value:.2f}"


def _time(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _ledger_json(ledger: FinanceLedger) -> dict[str, Any]:
    return {
        "ledger_id": ledger.ledger_id,
        "ledger_name": ledger.ledger_name,
        "currency": ledger.currency,
        "ledger_kind": COMPANY_FINANCE_LEDGER_KIND,
        "opening_date": ledger.opening_date.isoformat(),
        "opening_balance": _money(ledger.opening_balance),
        "current_balance": _money(ledger.current_balance),
        "created_at": _time(ledger.created_at),
        "updated_at": _time(ledger.updated_at),
    }


def _entry_json(entry: FinanceEntry) -> dict[str, Any]:
    payload = {
        "entry_id": entry.entry_id,
        "ledger_id": entry.ledger_id,
        "entry_date": entry.entry_date.isoformat(),
        "type": entry.entry_type,
        "amount": _money(entry.amount),
        "category": entry.category,
        "description": entry.description,
        "proof_file_id": entry.proof_file_id,
        "proof_filename": entry.proof_filename,
        "proof_missing": entry.proof_file_id is None,
        "run_id": entry.run_id,
        "agent_id": entry.agent_id,
        "idempotency_key": entry.idempotency_key,
        "reverses_entry_id": entry.reverses_entry_id,
        "approval_id": entry.approval_id,
        "source": entry.source,
        "recorded_by": entry.recorded_by,
        "created_at": _time(entry.created_at),
    }
    if entry.balance_after is not None:
        payload["balance_after"] = _money(entry.balance_after)
    return payload


def _summary_json(summary: FinanceSummary) -> dict[str, Any]:
    return {
        "ledger_id": summary.ledger_id,
        "ledger_kind": COMPANY_FINANCE_LEDGER_KIND,
        "currency": summary.currency,
        "month": summary.month,
        "range": {
            "from": summary.date_from.isoformat() if summary.date_from else None,
            "to": summary.date_to.isoformat() if summary.date_to else None,
        },
        "opening_balance": _money(summary.opening_balance),
        "income": _money(summary.income),
        "expense": _money(summary.expense),
        "net": _money(summary.net),
        "closing_balance": _money(summary.closing_balance),
        "current_balance": _money(summary.current_balance),
        "entry_count": summary.entry_count,
        "proof_missing_count": summary.proof_missing_count,
        "by_category": [
            {
                "category": item.category,
                "type": item.entry_type,
                "amount": _money(item.amount),
            }
            for item in summary.by_category
        ],
    }


def _raise_http(exc: FinanceLedgerError) -> None:
    if isinstance(exc, FinanceNotFound):
        raise HTTPException(404, str(exc))
    if isinstance(exc, FinanceConflict):
        raise HTTPException(409, str(exc))
    if isinstance(exc, FinanceApprovalRequired):
        raise HTTPException(403, str(exc))
    if isinstance(exc, FinanceValidationError):
        raise HTTPException(422, str(exc))
    raise HTTPException(503, "finance ledger operation failed")


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(400, "JSON object required") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "JSON object required")
    return body


def _date_param(value: str | None, *, field: str) -> date | None:
    if value is None or value == "":
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(422, f"{field} must be an ISO date (YYYY-MM-DD)") from exc


def create_finance_router(
    *,
    resolve_service: Callable[[Principal], Any],
    authorize: Callable[[Principal, str], Any],
    approval_service: Any | None = None,
    verify_approval: Callable[..., Any] | None = None,
    audit_writer: Callable[[dict[str, Any]], Any] | None = None,
) -> APIRouter:
    """Mount company-finance routes on an authenticated host.

    ``resolve_service`` returns a ``FinanceLedgerService`` bound to the
    principal's tenant. ``verify_approval`` verifies and consumes a B1 approval
    with the canonical action/resource/parameters produced by this module.
    """
    router = APIRouter(prefix="/api/platform/v1/finance", tags=["finance"])

    async def service_for(actor: Principal) -> Any:
        service = resolve_service(actor)
        if inspect.isawaitable(service):
            service = await service
        return service

    async def require(actor: Principal, permission: str) -> None:
        result = authorize(actor, permission)
        if inspect.isawaitable(result):
            result = await result
        if result is not True:
            raise HTTPException(403, f"{permission} permission required")

    async def audit(
        actor: Principal, action: str, resource_id: str, detail: dict[str, Any], *,
        outcome: str, best_effort: bool = False,
    ) -> None:
        # platform_identity_audit only accepts succeeded / denied / failed.
        # Never write "started" here; that is a tool-audit vocabulary, not the
        # identity audit vocabulary.
        if outcome not in {"succeeded", "denied", "failed"}:
            raise ValueError("unsupported finance audit outcome")
        if audit_writer is None:
            if best_effort:
                return
            raise HTTPException(503, "finance audit writer is not configured")
        event = {
            "tenant_id": actor.tenant_id,
            "actor_id": actor.user_id,
            "action": action,
            "resource_type": "finance_ledger",
            "resource_id": resource_id,
            "outcome": outcome,
            "detail": detail,
        }
        try:
            result = audit_writer(event)
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            if best_effort:
                return
            raise HTTPException(
                503,
                "finance audit write failed after the change was applied; "
                "retry with the same idempotency key",
            ) from exc

    async def run_audited(
        actor: Principal, action: str, resource_id: str, detail: dict[str, Any],
        operation: Callable[[], Any],
    ) -> Any:
        try:
            result = await operation()
        except FinanceLedgerError as exc:
            await audit(
                actor, action, resource_id, detail,
                outcome="failed", best_effort=True,
            )
            _raise_http(exc)
        except Exception:
            await audit(
                actor, action, resource_id, detail,
                outcome="failed", best_effort=True,
            )
            raise
        await audit(actor, action, resource_id, detail, outcome="succeeded")
        return result

    def ledger_scope(service: Any, ledger_id: str) -> str:
        # The platform runs one company ledger per tenant; anything else is a
        # miss rather than an implicit second book.
        if ledger_id != service.ledger_id:
            raise HTTPException(404, "finance ledger not found")
        return ledger_id

    @router.get("/ledgers")
    async def list_ledgers(request: Request):
        actor = _principal(request)
        await require(actor, READ_PERMISSION)
        service = await service_for(actor)
        items = await service.list_ledgers(tenant_id=actor.tenant_id)
        return {
            "items": [_ledger_json(item) for item in items],
            "ledger_kind": COMPANY_FINANCE_LEDGER_KIND,
            "currency": SUPPORTED_CURRENCY,
        }

    @router.post("/ledgers", status_code=201)
    async def create_ledger(request: Request, response: Response):
        actor = _principal(request)
        await require(actor, WRITE_PERMISSION)
        body = await _json_body(request)
        service = await service_for(actor)
        ledger_id = str(body.get("ledger_id") or service.ledger_id)
        ledger, created = await run_audited(
            actor, "finance.ledger.create", ledger_id,
            {"opening_balance": str(body.get("opening_balance", "0.00"))},
            lambda: service.create_ledger(
                tenant_id=actor.tenant_id,
                ledger_id=ledger_id,
                ledger_name=body.get("ledger_name"),
                currency=body.get("currency", SUPPORTED_CURRENCY),
                opening_date=body.get("opening_date"),
                opening_balance=body.get("opening_balance", "0.00"),
            ),
        )
        response.status_code = 201 if created else 200
        return _ledger_json(ledger)

    @router.get("/ledgers/{ledger_id}")
    async def get_ledger(ledger_id: str, request: Request):
        actor = _principal(request)
        await require(actor, READ_PERMISSION)
        service = await service_for(actor)
        ledger_scope(service, ledger_id)
        try:
            ledger = await service.get_ledger(
                tenant_id=actor.tenant_id, ledger_id=ledger_id,
            )
        except FinanceLedgerError as exc:
            _raise_http(exc)
        return _ledger_json(ledger)

    @router.get("/ledgers/{ledger_id}/entries")
    async def list_entries(
        ledger_id: str, request: Request,
        date_from: str | None = Query(None, alias="from"),
        date_to: str | None = Query(None, alias="to"),
        entry_type: str | None = Query(None, alias="type"),
        category: str | None = None,
        limit: int = Query(50, ge=1, le=200),
        cursor: str | None = None,
    ):
        actor = _principal(request)
        await require(actor, READ_PERMISSION)
        service = await service_for(actor)
        ledger_scope(service, ledger_id)
        cursor_value = None
        if cursor:
            try:
                decoded = decode_cursor(cursor)
                cursor_value = (
                    date.fromisoformat(str(decoded["date"])), str(decoded["id"]),
                )
            except (ValueError, KeyError, TypeError) as exc:
                raise HTTPException(400, "invalid pagination cursor") from exc
        try:
            rows, has_more = await service.list_entries(
                tenant_id=actor.tenant_id, ledger_id=ledger_id,
                date_from=_date_param(date_from, field="from"),
                date_to=_date_param(date_to, field="to"),
                entry_type=entry_type, category=category,
                cursor=cursor_value, limit=limit,
            )
        except FinanceLedgerError as exc:
            _raise_http(exc)
        next_cursor = None
        if has_more and rows:
            last = rows[-1]
            next_cursor = encode_cursor(
                {"date": last.entry_date.isoformat(), "id": last.entry_id}
            )
        return {"items": [_entry_json(row) for row in rows], "next_cursor": next_cursor}

    @router.post("/ledgers/{ledger_id}/entries", status_code=201)
    async def add_entry(ledger_id: str, request: Request):
        actor = _principal(request)
        await require(actor, WRITE_PERMISSION)
        service = await service_for(actor)
        ledger_scope(service, ledger_id)
        body = await _json_body(request)
        header_key = request.headers.get("Idempotency-Key")
        body_key = body.get("idempotency_key")
        if header_key and body_key and str(body_key) != header_key:
            raise HTTPException(400, "conflicting idempotency keys")
        idempotency_key = header_key or body_key
        if not idempotency_key:
            raise HTTPException(422, "Idempotency-Key is required")
        entry_type = str(body.get("type") or "").strip().lower()
        approval_id = body.get("approval_id")
        if entry_type == "expense" and not approval_id:
            if approval_service is None:
                raise HTTPException(503, "approval service is not configured")
            try:
                entry_input = normalize_entry_input(
                    entry_type=body.get("type"), amount=body.get("amount"),
                    category=body.get("category"), entry_date=body.get("entry_date"),
                    description=body.get("description"),
                    proof_file_id=body.get("proof_file_id"),
                )
                await service.get_ledger(tenant_id=actor.tenant_id, ledger_id=ledger_id)
                await service.validate_proof(
                    tenant_id=actor.tenant_id,
                    proof_file_id=entry_input.proof_file_id,
                )
            except FinanceLedgerError as exc:
                _raise_http(exc)
            parameters = approval_parameters(entry_input, ledger_id)
            record = await approval_service.request(
                tenant_id=actor.tenant_id, actor_id=actor.user_id,
                action=FINANCE_APPROVAL_ACTION,
                resource=finance_approval_resource(ledger_id),
                parameters=parameters,
                risk_level=RiskLevel.EXTERNAL_OR_IRREVERSIBLE,
            )
            return JSONResponse(status_code=202, content={
                "status": "approval_required",
                "ledger_id": ledger_id,
                "ledger_kind": COMPANY_FINANCE_LEDGER_KIND,
                "approval_id": record.approval_id,
                "approval_status": record.status,
                "action": FINANCE_APPROVAL_ACTION,
                "resource": finance_approval_resource(ledger_id),
                "parameters": parameters,
                "expires_at": record.expires_at.isoformat(),
                "idempotency_key": str(idempotency_key),
            })
        entry, replay = await run_audited(
            actor, "finance.entry.create", ledger_id,
            {
                "ledger_id": ledger_id, "idempotency_key": str(idempotency_key),
                "type": body.get("type"),
                "amount": str(body.get("amount")), "category": body.get("category"),
                "approval_id": approval_id,
            },
            lambda: service.add_entry(
                tenant_id=actor.tenant_id, actor_id=actor.user_id,
                ledger_id=ledger_id, entry_type=body.get("type"),
                amount=body.get("amount"), category=body.get("category"),
                entry_date=body.get("entry_date"),
                description=body.get("description"),
                proof_file_id=body.get("proof_file_id"),
                idempotency_key=idempotency_key,
                approval_id=approval_id,
                run_id=body.get("run_id"), agent_id=body.get("agent_id"),
            ),
        )
        return {
            **_entry_json(entry),
            "idempotent_replay": replay,
            "idempotency_key": entry.idempotency_key,
        }

    @router.post("/ledgers/{ledger_id}/entries/{entry_id}/reverse", status_code=201)
    async def reverse_entry(ledger_id: str, entry_id: str, request: Request):
        actor = _principal(request)
        await require(actor, WRITE_PERMISSION)
        service = await service_for(actor)
        ledger_scope(service, ledger_id)
        body = await _json_body(request)
        entry = await run_audited(
            actor, "finance.entry.reverse", entry_id,
            {"ledger_id": ledger_id, "reverses_entry_id": entry_id,
             "reason": body.get("reason")},
            lambda: service.reverse_entry(
                tenant_id=actor.tenant_id, actor_id=actor.user_id,
                ledger_id=ledger_id, entry_id=entry_id,
                reason=body.get("reason"), entry_date=body.get("entry_date"),
            ),
        )
        return _entry_json(entry)

    @router.patch("/ledgers/{ledger_id}/entries/{entry_id}/proof")
    async def attach_proof(ledger_id: str, entry_id: str, request: Request):
        actor = _principal(request)
        await require(actor, WRITE_PERMISSION)
        service = await service_for(actor)
        ledger_scope(service, ledger_id)
        body = await _json_body(request)
        entry = await run_audited(
            actor, "finance.entry.proof.attach", entry_id,
            {"ledger_id": ledger_id, "proof_file_id": body.get("proof_file_id")},
            lambda: service.attach_proof(
                tenant_id=actor.tenant_id, ledger_id=ledger_id,
                entry_id=entry_id, proof_file_id=body.get("proof_file_id"),
            ),
        )
        return _entry_json(entry)

    @router.get("/summary")
    async def get_summary(
        request: Request,
        month: str | None = None,
        date_from: str | None = Query(None, alias="from"),
        date_to: str | None = Query(None, alias="to"),
        ledger_id: str | None = None,
    ):
        actor = _principal(request)
        await require(actor, READ_PERMISSION)
        service = await service_for(actor)
        resolved = ledger_scope(service, ledger_id or service.ledger_id)
        try:
            summary = await service.summary(
                tenant_id=actor.tenant_id, ledger_id=resolved, month=month,
                date_from=_date_param(date_from, field="from"),
                date_to=_date_param(date_to, field="to"),
            )
        except FinanceLedgerError as exc:
            _raise_http(exc)
        return _summary_json(summary)

    return router


__all__ = ["create_finance_router"]
