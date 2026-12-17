"""Company finance ledger service.

The company book stores real cash movements in ``platform_finance_ledger`` and
``platform_finance_entries``. It is a single-currency (CNY), single-ledger
(``main``) book and is deliberately named separately from the run cost ledger
(``platform_usage_ledger`` + quota cost tables); the two books never write to
each other.

Invariants:

* money is ``Decimal`` with exactly two decimal places and is transported as a
  string, so binary floats never enter the ledger;
* ``current_balance = opening_balance + income - expense`` and the balance is
  maintained by the database trigger inside the same transaction that inserts
  the entry (there is no second, service-side balance update);
* every write is tenant-scoped and every expense needs a consumed B1 approval;
* entries are append-only: corrections are new reversal entries.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable, Protocol
from uuid import uuid4

MONEY = Decimal("0.01")
SUPPORTED_CURRENCY = "CNY"
COMPANY_FINANCE_LEDGER_KIND = "company_finance"
DEFAULT_LEDGER_ID = "main"
FINANCE_APPROVAL_ACTION = "finance.entry.expense"
ENTRY_TYPES = ("income", "expense")

_LEDGER_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

ApprovalVerifier = Callable[..., Awaitable[bool]]


class FinanceLedgerError(Exception):
    """Base class for company finance ledger errors."""


class FinanceNotFound(FinanceLedgerError):
    """The requested ledger or entry does not exist for this tenant."""


class FinanceValidationError(FinanceLedgerError):
    """Input violates the ledger contract."""


class FinanceConflict(FinanceLedgerError):
    """The request conflicts with an existing immutable record."""


class FinanceApprovalRequired(FinanceLedgerError):
    """An expense needs a valid, unconsumed B1 approval."""


@dataclass(frozen=True)
class FinanceLedger:
    tenant_id: str
    ledger_id: str
    ledger_name: str
    currency: str
    opening_date: date
    opening_balance: Decimal
    current_balance: Decimal
    ledger_kind: str = COMPANY_FINANCE_LEDGER_KIND
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class FinanceEntry:
    tenant_id: str
    entry_id: str
    ledger_id: str
    entry_date: date
    entry_type: str
    amount: Decimal
    category: str
    description: str | None = None
    proof_file_id: str | None = None
    run_id: str | None = None
    agent_id: str | None = None
    idempotency_key: str | None = None
    reverses_entry_id: str | None = None
    approval_id: str | None = None
    source: str = "manual"
    recorded_by: str | None = None
    created_at: datetime | None = None
    proof_filename: str | None = None
    balance_after: Decimal | None = None


@dataclass(frozen=True)
class CategoryTotal:
    category: str
    entry_type: str
    amount: Decimal


@dataclass(frozen=True)
class FinanceSummaryData:
    opening_balance: Decimal
    income: Decimal
    expense: Decimal
    entry_count: int
    proof_missing_count: int
    current_balance: Decimal
    by_category: tuple[CategoryTotal, ...]


@dataclass(frozen=True)
class FinanceSummary:
    tenant_id: str
    ledger_id: str
    currency: str
    ledger_kind: str
    date_from: date | None
    date_to: date | None
    month: str | None
    opening_balance: Decimal
    income: Decimal
    expense: Decimal
    net: Decimal
    closing_balance: Decimal
    current_balance: Decimal
    entry_count: int
    proof_missing_count: int
    by_category: tuple[CategoryTotal, ...]


@dataclass(frozen=True)
class EntryInput:
    entry_date: date
    entry_type: str
    amount: Decimal
    category: str
    description: str | None
    proof_file_id: str | None


class FinanceLedgerRepository(Protocol):
    async def create_ledger(self, ledger: FinanceLedger) -> tuple[FinanceLedger, bool]: ...

    async def get_ledger(self, tenant_id: str, ledger_id: str) -> FinanceLedger | None: ...

    async def list_ledgers(self, tenant_id: str) -> list[FinanceLedger]: ...

    async def find_entry_by_idempotency(
        self, tenant_id: str, ledger_id: str, idempotency_key: str,
    ) -> FinanceEntry | None: ...

    async def insert_entry(self, entry: FinanceEntry) -> tuple[FinanceEntry, bool]: ...

    async def get_entry(
        self, tenant_id: str, ledger_id: str, entry_id: str,
    ) -> FinanceEntry | None: ...

    async def find_reversal(
        self, tenant_id: str, ledger_id: str, reverses_entry_id: str,
    ) -> FinanceEntry | None: ...

    async def attach_proof(
        self, tenant_id: str, ledger_id: str, entry_id: str, proof_file_id: str,
    ) -> FinanceEntry | None: ...

    async def available_proof_filename(self, tenant_id: str, asset_id: str) -> str | None: ...

    async def list_entries(
        self, tenant_id: str, ledger_id: str, *,
        date_from: date | None = None, date_to: date | None = None,
        entry_type: str | None = None, category: str | None = None,
        cursor: tuple[Any, ...] | None = None, limit: int = 50,
    ) -> tuple[list[FinanceEntry], bool]: ...

    async def summary(
        self, tenant_id: str, ledger_id: str, *,
        date_from: date | None = None, date_to: date | None = None,
    ) -> FinanceSummaryData: ...


def _money(value: Any, *, field: str, allow_zero: bool = False,
           allow_negative: bool = False) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise FinanceValidationError(
            f"{field} must be a decimal string with at most 2 decimal places"
        )
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise FinanceValidationError(f"{field} is required")
        try:
            amount = Decimal(text)
        except InvalidOperation as exc:
            raise FinanceValidationError(f"{field} must be a decimal number") from exc
    else:
        raise FinanceValidationError(f"{field} must be a decimal string")
    if not amount.is_finite():
        raise FinanceValidationError(f"{field} must be finite")
    if amount != amount.quantize(MONEY):
        raise FinanceValidationError(f"{field} must have at most 2 decimal places")
    amount = amount.quantize(MONEY)
    if not allow_negative and amount < 0:
        raise FinanceValidationError(f"{field} must not be negative")
    if not allow_zero and amount <= 0:
        raise FinanceValidationError(f"{field} must be greater than zero")
    return amount


def _text(value: Any, *, field: str, max_length: int, required: bool = True) -> str | None:
    if value is None:
        if required:
            raise FinanceValidationError(f"{field} is required")
        return None
    if not isinstance(value, str):
        raise FinanceValidationError(f"{field} must be a string")
    text = value.strip()
    if not text:
        if required:
            raise FinanceValidationError(f"{field} is required")
        return None
    if len(text) > max_length:
        raise FinanceValidationError(f"{field} must be at most {max_length} characters")
    return text


def _parse_date(value: Any, *, field: str, default: date | None = None) -> date:
    if value is None or value == "":
        if default is not None:
            return default
        raise FinanceValidationError(f"{field} is required")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise FinanceValidationError(f"{field} must be an ISO date (YYYY-MM-DD)") from exc


def _today() -> date:
    return datetime.now(timezone.utc).date()


def normalize_entry_input(
    *, entry_type: Any, amount: Any, category: Any,
    entry_date: Any = None, description: Any = None,
    proof_file_id: Any = None,
) -> EntryInput:
    """Validate and normalise one manual entry payload."""
    kind = entry_type.strip().lower() if isinstance(entry_type, str) else ""
    if kind not in ENTRY_TYPES:
        raise FinanceValidationError("type must be 'income' or 'expense'")
    return EntryInput(
        entry_date=_parse_date(entry_date, field="entry_date", default=_today()),
        entry_type=kind,
        amount=_money(amount, field="amount"),
        category=_text(category, field="category", max_length=64) or "",
        description=_text(description, field="description", max_length=2000, required=False),
        proof_file_id=_text(
            proof_file_id, field="proof_file_id", max_length=64, required=False,
        ),
    )


def finance_approval_resource(ledger_id: str) -> str:
    """Stable approval resource for one ledger."""
    return f"finance:ledger:{ledger_id}"


def approval_parameters(entry: EntryInput, ledger_id: str) -> dict[str, str]:
    """Canonical parameters bound by the human approval digest.

    The approve-then-record flow must use this exact shape on both sides, which
    is why the API exposes ``POST /finance/ledgers/{id}/entries/approval``.
    """
    return {
        "ledger_id": ledger_id,
        "entry_date": entry.entry_date.isoformat(),
        "type": entry.entry_type,
        "amount": f"{entry.amount:.2f}",
        "category": entry.category,
        "description": entry.description or "",
        "proof_file_id": entry.proof_file_id or "",
    }


def _same_entry(existing: FinanceEntry, requested: FinanceEntry) -> bool:
    return (
        existing.entry_date == requested.entry_date
        and existing.entry_type == requested.entry_type
        and existing.amount == requested.amount
        and existing.category == requested.category
        and (existing.description or "") == (requested.description or "")
        and (existing.proof_file_id or "") == (requested.proof_file_id or "")
    )


class FinanceLedgerService:
    """Single-ledger, single-currency company finance service."""

    def __init__(
        self, repository: FinanceLedgerRepository, *,
        ledger_id: str = DEFAULT_LEDGER_ID,
        verify_approval: ApprovalVerifier | None = None,
    ) -> None:
        if not _LEDGER_ID.fullmatch(ledger_id):
            raise ValueError("ledger_id is invalid")
        self.repository = repository
        self.ledger_id = ledger_id
        self.verify_approval = verify_approval

    def _resolve_ledger_id(self, ledger_id: str | None) -> str:
        resolved = ledger_id or self.ledger_id
        if resolved != self.ledger_id:
            raise FinanceNotFound(f"finance ledger '{resolved}' does not exist")
        return resolved

    async def create_ledger(
        self, *, tenant_id: str, ledger_name: Any = None,
        opening_date: Any = None, opening_balance: Any = "0.00",
        currency: Any = SUPPORTED_CURRENCY, ledger_id: str | None = None,
    ) -> tuple[FinanceLedger, bool]:
        resolved = self._resolve_ledger_id(ledger_id)
        if not _LEDGER_ID.fullmatch(resolved):
            raise FinanceValidationError("ledger_id is invalid")
        name = _text(
            ledger_name if ledger_name is not None else "公司财务账",
            field="ledger_name", max_length=128,
        ) or ""
        code = str(currency or SUPPORTED_CURRENCY).strip().upper()
        if not _CURRENCY.fullmatch(code) or code != SUPPORTED_CURRENCY:
            raise FinanceValidationError(f"currency must be {SUPPORTED_CURRENCY}")
        balance = _money(
            opening_balance, field="opening_balance", allow_zero=True, allow_negative=True,
        )
        ledger = FinanceLedger(
            tenant_id=tenant_id, ledger_id=resolved, ledger_name=name,
            currency=code, opening_date=_parse_date(
                opening_date, field="opening_date", default=_today(),
            ),
            opening_balance=balance, current_balance=balance,
        )
        return await self.repository.create_ledger(ledger)

    async def list_ledgers(self, *, tenant_id: str) -> list[FinanceLedger]:
        return await self.repository.list_ledgers(tenant_id)

    async def get_ledger(
        self, *, tenant_id: str, ledger_id: str | None = None,
    ) -> FinanceLedger:
        resolved = self._resolve_ledger_id(ledger_id)
        ledger = await self.repository.get_ledger(tenant_id, resolved)
        if ledger is None:
            raise FinanceNotFound(f"finance ledger '{resolved}' does not exist")
        return ledger

    async def validate_proof(self, *, tenant_id: str, proof_file_id: Any) -> str | None:
        """Validate an optional proof asset without writing anything."""
        asset = _text(
            proof_file_id, field="proof_file_id", max_length=64, required=False,
        )
        if asset is None:
            return None
        filename = await self.repository.available_proof_filename(tenant_id, asset)
        if filename is None:
            raise FinanceValidationError(
                "proof_file_id does not exist in this tenant or is not available"
            )
        return asset

    async def add_entry(
        self, *, tenant_id: str, actor_id: str,
        entry_type: Any, amount: Any, category: Any,
        entry_date: Any = None, description: Any = None,
        proof_file_id: Any = None, idempotency_key: Any = None,
        approval_id: Any = None, run_id: str | None = None,
        agent_id: str | None = None, source: str = "manual",
        ledger_id: str | None = None,
    ) -> tuple[FinanceEntry, bool]:
        resolved = self._resolve_ledger_id(ledger_id)
        entry_input = normalize_entry_input(
            entry_type=entry_type, amount=amount, category=category,
            entry_date=entry_date, description=description, proof_file_id=proof_file_id,
        )
        key = _text(
            idempotency_key, field="idempotency_key", max_length=200, required=False,
        )
        approval = _text(approval_id, field="approval_id", max_length=64, required=False)
        if entry_input.entry_type == "expense" and not approval:
            raise FinanceApprovalRequired("expense entries require an approved approval_id")
        if await self.repository.get_ledger(tenant_id, resolved) is None:
            raise FinanceNotFound(f"finance ledger '{resolved}' does not exist")
        if entry_input.proof_file_id:
            await self.validate_proof(
                tenant_id=tenant_id, proof_file_id=entry_input.proof_file_id,
            )
        if key:
            existing = await self.repository.find_entry_by_idempotency(
                tenant_id, resolved, key,
            )
            if existing is not None:
                requested = self._build_entry(
                    tenant_id=tenant_id, actor_id=actor_id, ledger_id=resolved,
                    entry_input=entry_input, idempotency_key=key, approval_id=approval,
                    run_id=run_id, agent_id=agent_id, source=source,
                )
                if not _same_entry(existing, requested):
                    raise FinanceConflict(
                        "idempotency key was already used with a different entry"
                    )
                return existing, True
        if entry_input.entry_type == "expense":
            await self._consume_approval(
                tenant_id=tenant_id, actor_id=actor_id, ledger_id=resolved,
                approval_id=approval or "", entry_input=entry_input,
            )
        entry = self._build_entry(
            tenant_id=tenant_id, actor_id=actor_id, ledger_id=resolved,
            entry_input=entry_input, idempotency_key=key, approval_id=approval,
            run_id=run_id, agent_id=agent_id, source=source,
        )
        return await self.repository.insert_entry(entry)

    def _build_entry(
        self, *, tenant_id: str, actor_id: str, ledger_id: str,
        entry_input: EntryInput, idempotency_key: str | None,
        approval_id: str | None, run_id: str | None, agent_id: str | None,
        source: str, reverses_entry_id: str | None = None,
    ) -> FinanceEntry:
        return FinanceEntry(
            tenant_id=tenant_id, entry_id=str(uuid4()), ledger_id=ledger_id,
            entry_date=entry_input.entry_date, entry_type=entry_input.entry_type,
            amount=entry_input.amount, category=entry_input.category,
            description=entry_input.description, proof_file_id=entry_input.proof_file_id,
            run_id=run_id, agent_id=agent_id, idempotency_key=idempotency_key,
            reverses_entry_id=reverses_entry_id, approval_id=approval_id,
            source=source, recorded_by=actor_id,
        )

    async def _consume_approval(
        self, *, tenant_id: str, actor_id: str, ledger_id: str,
        approval_id: str, entry_input: EntryInput,
    ) -> None:
        if self.verify_approval is None:
            raise FinanceApprovalRequired("expense approval is not configured")
        approved = await self.verify_approval(
            tenant_id=tenant_id, actor_id=actor_id, approval_id=approval_id,
            action=FINANCE_APPROVAL_ACTION,
            resource=finance_approval_resource(ledger_id),
            parameters=approval_parameters(entry_input, ledger_id),
        )
        if approved is not True:
            raise FinanceApprovalRequired(
                "approval is missing, expired, already consumed, or does not match this entry"
            )

    async def reverse_entry(
        self, *, tenant_id: str, actor_id: str, entry_id: str,
        reason: Any = None, entry_date: Any = None,
        ledger_id: str | None = None,
    ) -> FinanceEntry:
        resolved = self._resolve_ledger_id(ledger_id)
        original = await self.repository.get_entry(tenant_id, resolved, entry_id)
        if original is None:
            raise FinanceNotFound(f"finance entry '{entry_id}' does not exist")
        if await self.repository.find_reversal(tenant_id, resolved, entry_id) is not None:
            raise FinanceConflict("finance entry was already reversed")
        note = _text(reason, field="reason", max_length=1900, required=False)
        description = f"冲正 {entry_id}" + (f": {note}" if note else "")
        reversal = FinanceEntry(
            tenant_id=tenant_id, entry_id=str(uuid4()), ledger_id=resolved,
            entry_date=_parse_date(entry_date, field="entry_date", default=_today()),
            entry_type="income" if original.entry_type == "expense" else "expense",
            amount=original.amount, category=original.category,
            description=description[:2000], proof_file_id=None,
            idempotency_key=f"reverse:{entry_id}",
            reverses_entry_id=entry_id, approval_id=None, source="reversal",
            recorded_by=actor_id,
        )
        return (await self.repository.insert_entry(reversal))[0]

    async def attach_proof(
        self, *, tenant_id: str, entry_id: str, proof_file_id: Any,
        ledger_id: str | None = None,
    ) -> FinanceEntry:
        resolved = self._resolve_ledger_id(ledger_id)
        asset = _text(proof_file_id, field="proof_file_id", max_length=64)
        assert asset is not None
        entry = await self.repository.get_entry(tenant_id, resolved, entry_id)
        if entry is None:
            raise FinanceNotFound(f"finance entry '{entry_id}' does not exist")
        if entry.proof_file_id:
            if entry.proof_file_id == asset:
                return entry
            raise FinanceConflict("finance entry already has a different proof file")
        if await self.repository.available_proof_filename(tenant_id, asset) is None:
            raise FinanceValidationError(
                "proof_file_id does not exist in this tenant or is not available"
            )
        updated = await self.repository.attach_proof(tenant_id, resolved, entry_id, asset)
        if updated is None:
            raise FinanceConflict("finance entry proof file was changed concurrently")
        return updated

    async def list_entries(
        self, *, tenant_id: str, ledger_id: str | None = None,
        date_from: date | None = None, date_to: date | None = None,
        entry_type: str | None = None, category: str | None = None,
        cursor: tuple[Any, ...] | None = None, limit: int = 50,
    ) -> tuple[list[FinanceEntry], bool]:
        resolved = self._resolve_ledger_id(ledger_id)
        if await self.repository.get_ledger(tenant_id, resolved) is None:
            raise FinanceNotFound(f"finance ledger '{resolved}' does not exist")
        if date_from and date_to and date_from > date_to:
            raise FinanceValidationError("from must not be after to")
        if entry_type is not None:
            entry_type = entry_type.strip().lower()
            if entry_type not in ENTRY_TYPES:
                raise FinanceValidationError("type must be 'income' or 'expense'")
        if not 1 <= limit <= 200:
            raise FinanceValidationError("limit must be between 1 and 200")
        return await self.repository.list_entries(
            tenant_id, resolved, date_from=date_from, date_to=date_to,
            entry_type=entry_type, category=category, cursor=cursor, limit=limit,
        )

    async def summary(
        self, *, tenant_id: str, ledger_id: str | None = None,
        month: str | None = None, date_from: date | None = None,
        date_to: date | None = None,
    ) -> FinanceSummary:
        resolved = self._resolve_ledger_id(ledger_id)
        ledger = await self.repository.get_ledger(tenant_id, resolved)
        if ledger is None:
            raise FinanceNotFound(f"finance ledger '{resolved}' does not exist")
        if month is not None:
            if not _MONTH.fullmatch(month):
                raise FinanceValidationError("month must be YYYY-MM")
            if date_from is not None or date_to is not None:
                raise FinanceValidationError("month cannot be combined with from/to")
            year, value = (int(part) for part in month.split("-"))
            date_from = date(year, value, 1)
            date_to = date(year, value, calendar.monthrange(year, value)[1])
        if date_from and date_to and date_from > date_to:
            raise FinanceValidationError("from must not be after to")
        data = await self.repository.summary(
            tenant_id, resolved, date_from=date_from, date_to=date_to,
        )
        net = (data.income - data.expense).quantize(MONEY)
        return FinanceSummary(
            tenant_id=tenant_id, ledger_id=resolved, currency=ledger.currency,
            ledger_kind=ledger.ledger_kind, date_from=date_from, date_to=date_to,
            month=month, opening_balance=data.opening_balance,
            income=data.income, expense=data.expense, net=net,
            closing_balance=(data.opening_balance + net).quantize(MONEY),
            current_balance=data.current_balance,
            entry_count=data.entry_count,
            proof_missing_count=data.proof_missing_count,
            by_category=data.by_category,
        )


class InMemoryFinanceLedgerRepository:
    """Process-local repository used by tests and local prototypes."""

    def __init__(self) -> None:
        self.ledgers: dict[tuple[str, str], FinanceLedger] = {}
        self.entries: list[FinanceEntry] = []
        self.available_assets: dict[tuple[str, str], str] = {}

    def seed_proof_asset(self, tenant_id: str, asset_id: str, filename: str) -> None:
        self.available_assets[(tenant_id, asset_id)] = filename

    async def create_ledger(self, ledger: FinanceLedger) -> tuple[FinanceLedger, bool]:
        key = (ledger.tenant_id, ledger.ledger_id)
        existing = self.ledgers.get(key)
        if existing is not None:
            return existing, False
        self.ledgers[key] = ledger
        return ledger, True

    async def get_ledger(self, tenant_id: str, ledger_id: str) -> FinanceLedger | None:
        return self.ledgers.get((tenant_id, ledger_id))

    async def list_ledgers(self, tenant_id: str) -> list[FinanceLedger]:
        return [item for (tenant, _), item in sorted(self.ledgers.items()) if tenant == tenant_id]

    async def find_entry_by_idempotency(
        self, tenant_id: str, ledger_id: str, idempotency_key: str,
    ) -> FinanceEntry | None:
        for item in self.entries:
            if (
                item.tenant_id == tenant_id and item.ledger_id == ledger_id
                and item.idempotency_key == idempotency_key
            ):
                return item
        return None

    async def insert_entry(self, entry: FinanceEntry) -> tuple[FinanceEntry, bool]:
        if entry.idempotency_key:
            existing = await self.find_entry_by_idempotency(
                entry.tenant_id, entry.ledger_id, entry.idempotency_key,
            )
            if existing is not None:
                return existing, True
        ledger = await self.get_ledger(entry.tenant_id, entry.ledger_id)
        if ledger is None:
            raise FinanceNotFound(f"finance ledger '{entry.ledger_id}' does not exist")
        delta = entry.amount if entry.entry_type == "income" else -entry.amount
        balance = (ledger.current_balance + delta).quantize(MONEY)
        self.ledgers[(ledger.tenant_id, ledger.ledger_id)] = replace(
            ledger, current_balance=balance, updated_at=datetime.now(timezone.utc),
        )
        stored = replace(
            entry, created_at=datetime.now(timezone.utc), balance_after=balance,
        )
        self.entries.append(stored)
        return stored, False

    async def get_entry(
        self, tenant_id: str, ledger_id: str, entry_id: str,
    ) -> FinanceEntry | None:
        for item in self.entries:
            if (
                item.tenant_id == tenant_id and item.ledger_id == ledger_id
                and item.entry_id == entry_id
            ):
                return item
        return None

    async def find_reversal(
        self, tenant_id: str, ledger_id: str, reverses_entry_id: str,
    ) -> FinanceEntry | None:
        for item in self.entries:
            if (
                item.tenant_id == tenant_id and item.ledger_id == ledger_id
                and item.reverses_entry_id == reverses_entry_id
            ):
                return item
        return None

    async def attach_proof(
        self, tenant_id: str, ledger_id: str, entry_id: str, proof_file_id: str,
    ) -> FinanceEntry | None:
        for index, item in enumerate(self.entries):
            if (
                item.tenant_id == tenant_id and item.ledger_id == ledger_id
                and item.entry_id == entry_id
            ):
                if item.proof_file_id:
                    return None
                updated = replace(
                    item, proof_file_id=proof_file_id,
                    proof_filename=self.available_assets.get((tenant_id, proof_file_id)),
                )
                self.entries[index] = updated
                return updated
        return None

    async def available_proof_filename(self, tenant_id: str, asset_id: str) -> str | None:
        return self.available_assets.get((tenant_id, asset_id))

    async def list_entries(
        self, tenant_id: str, ledger_id: str, *,
        date_from: date | None = None, date_to: date | None = None,
        entry_type: str | None = None, category: str | None = None,
        cursor: tuple[Any, ...] | None = None, limit: int = 50,
    ) -> tuple[list[FinanceEntry], bool]:
        rows = [
            item for item in self.entries
            if item.tenant_id == tenant_id and item.ledger_id == ledger_id
            and (date_from is None or item.entry_date >= date_from)
            and (date_to is None or item.entry_date <= date_to)
            and (entry_type is None or item.entry_type == entry_type)
            and (category is None or item.category == category)
        ]
        rows.sort(
            key=lambda item: (
                item.entry_date,
                item.created_at or datetime.min.replace(tzinfo=timezone.utc),
                item.entry_id,
            ),
            reverse=True,
        )
        if cursor is not None:
            if len(cursor) >= 3:
                rows = [
                    item for item in rows
                    if (
                        item.entry_date,
                        item.created_at or datetime.min.replace(tzinfo=timezone.utc),
                        item.entry_id,
                    ) < (cursor[0], cursor[1], cursor[2])
                ]
            else:
                rows = [
                    item for item in rows
                    if (item.entry_date, item.entry_id) < (cursor[0], cursor[1])
                ]
        has_more = len(rows) > limit
        return rows[:limit], has_more

    async def summary(
        self, tenant_id: str, ledger_id: str, *,
        date_from: date | None = None, date_to: date | None = None,
    ) -> FinanceSummaryData:
        ledger = await self.get_ledger(tenant_id, ledger_id)
        if ledger is None:
            raise FinanceNotFound(f"finance ledger '{ledger_id}' does not exist")
        rows = [
            item for item in self.entries
            if item.tenant_id == tenant_id and item.ledger_id == ledger_id
        ]
        opening = ledger.opening_balance
        if date_from is not None:
            before = [item for item in rows if item.entry_date < date_from]
            opening += sum(
                (item.amount if item.entry_type == "income" else -item.amount
                 for item in before), Decimal("0.00"),
            )
        ranged = [
            item for item in rows
            if (date_from is None or item.entry_date >= date_from)
            and (date_to is None or item.entry_date <= date_to)
        ]
        income = sum(
            (item.amount for item in ranged if item.entry_type == "income"), Decimal("0.00"),
        ).quantize(MONEY)
        expense = sum(
            (item.amount for item in ranged if item.entry_type == "expense"), Decimal("0.00"),
        ).quantize(MONEY)
        totals: dict[tuple[str, str], Decimal] = {}
        for item in ranged:
            key = (item.category, item.entry_type)
            totals[key] = totals.get(key, Decimal("0.00")) + item.amount
        by_category = tuple(
            CategoryTotal(category=category, entry_type=kind, amount=total.quantize(MONEY))
            for (category, kind), total in sorted(totals.items())
        )
        return FinanceSummaryData(
            opening_balance=opening.quantize(MONEY), income=income, expense=expense,
            entry_count=len(ranged),
            proof_missing_count=sum(
                1 for item in ranged if item.proof_file_id is None
            ),
            current_balance=ledger.current_balance,
            by_category=by_category,
        )


__all__ = [
    "COMPANY_FINANCE_LEDGER_KIND",
    "DEFAULT_LEDGER_ID",
    "ENTRY_TYPES",
    "FINANCE_APPROVAL_ACTION",
    "SUPPORTED_CURRENCY",
    "ApprovalVerifier",
    "CategoryTotal",
    "EntryInput",
    "FinanceApprovalRequired",
    "FinanceConflict",
    "FinanceEntry",
    "FinanceLedger",
    "FinanceLedgerError",
    "FinanceLedgerRepository",
    "FinanceLedgerService",
    "FinanceNotFound",
    "FinanceSummary",
    "FinanceSummaryData",
    "FinanceValidationError",
    "InMemoryFinanceLedgerRepository",
    "approval_parameters",
    "finance_approval_resource",
    "normalize_entry_input",
]
