"""Company finance ledger service contract tests (stdlib only, in-memory repo)."""
from __future__ import annotations

import json
import unittest
from datetime import date
from decimal import Decimal

from agent_platform.finance.ledger import (
    FINANCE_APPROVAL_ACTION,
    FinanceApprovalRequired,
    FinanceConflict,
    FinanceLedgerService,
    FinanceNotFound,
    FinanceValidationError,
    InMemoryFinanceLedgerRepository,
    approval_parameters,
    finance_approval_resource,
    normalize_entry_input,
)


class RecordingApprovalVerifier:
    """Consumes exactly the approval tuple that was granted once."""

    def __init__(self) -> None:
        self.grants: set[tuple[str, ...]] = set()
        self.calls: list[dict] = []

    def grant(self, *, tenant_id: str, actor_id: str, approval_id: str,
              action: str, resource: str, parameters: dict) -> None:
        self.grants.add(self._key(
            tenant_id=tenant_id, actor_id=actor_id, approval_id=approval_id,
            action=action, resource=resource, parameters=parameters,
        ))

    @staticmethod
    def _key(**kwargs) -> tuple[str, ...]:
        return (
            kwargs["tenant_id"], kwargs["actor_id"], kwargs["approval_id"],
            kwargs["action"], kwargs["resource"],
            json.dumps(kwargs["parameters"], sort_keys=True, ensure_ascii=False),
        )

    async def __call__(self, **kwargs) -> bool:
        self.calls.append(kwargs)
        key = self._key(**kwargs)
        if key not in self.grants:
            return False
        self.grants.remove(key)
        return True


class FinanceLedgerServiceTests(unittest.IsolatedAsyncioTestCase):
    tenant = "tenant-a"
    actor = "user-1"

    async def asyncSetUp(self) -> None:
        self.repository = InMemoryFinanceLedgerRepository()
        self.repository.seed_proof_asset(self.tenant, "asset-1", "invoice.pdf")
        self.repository.seed_proof_asset(self.tenant, "asset-2", "receipt.pdf")
        self.verifier = RecordingApprovalVerifier()
        self.service = FinanceLedgerService(
            self.repository, verify_approval=self.verifier,
        )
        self.ledger, _ = await self.service.create_ledger(
            tenant_id=self.tenant, ledger_name="公司主账",
            opening_date=date(2026, 1, 1), opening_balance="1000.00",
        )

    def grant_expense(
        self, *, amount: str, category: str = "办公费",
        entry_date: str = "2026-12-05", approval_id: str = "approval-1",
        description: str | None = None, proof_file_id: str | None = None,
    ) -> None:
        entry_input = normalize_entry_input(
            entry_type="expense", amount=amount, category=category,
            entry_date=entry_date, description=description,
            proof_file_id=proof_file_id,
        )
        self.verifier.grant(
            tenant_id=self.tenant, actor_id=self.actor, approval_id=approval_id,
            action=FINANCE_APPROVAL_ACTION,
            resource=finance_approval_resource("main"),
            parameters=approval_parameters(entry_input, "main"),
        )

    async def add_income(self, amount: str, key: str, **kwargs):
        return await self.service.add_entry(
            tenant_id=self.tenant, actor_id=self.actor, entry_type="income",
            amount=amount, category=kwargs.pop("category", "服务费"),
            idempotency_key=key, **kwargs,
        )

    async def test_create_ledger_is_idempotent_and_single_currency(self):
        again, created = await self.service.create_ledger(
            tenant_id=self.tenant, ledger_name="另一个名字",
            opening_balance="5.00",
        )
        self.assertFalse(created)
        self.assertEqual(again.ledger_name, "公司主账")
        self.assertEqual(again.current_balance, Decimal("1000.00"))
        self.assertEqual(again.opening_balance, Decimal("1000.00"))
        with self.assertRaises(FinanceValidationError):
            await self.service.create_ledger(tenant_id=self.tenant, currency="USD")
        with self.assertRaises(FinanceNotFound):
            await self.service.create_ledger(tenant_id=self.tenant, ledger_id="second")

    async def test_income_without_proof_moves_balance(self):
        entry, replay = await self.add_income("200.50", "income-1")
        self.assertFalse(replay)
        self.assertEqual(entry.amount, Decimal("200.50"))
        self.assertEqual(entry.balance_after, Decimal("1200.50"))
        self.assertEqual(entry.source, "manual")
        self.assertEqual(entry.recorded_by, self.actor)
        ledger = await self.service.get_ledger(tenant_id=self.tenant)
        self.assertEqual(ledger.current_balance, Decimal("1200.50"))

    async def test_idempotent_replay_does_not_double_book(self):
        first, replay = await self.add_income("88.00", "same-key")
        self.assertFalse(replay)
        second, replay = await self.add_income("88.00", "same-key")
        self.assertTrue(replay)
        self.assertEqual(first.entry_id, second.entry_id)
        ledger = await self.service.get_ledger(tenant_id=self.tenant)
        self.assertEqual(ledger.current_balance, Decimal("1088.00"))
        with self.assertRaises(FinanceConflict):
            await self.add_income("99.00", "same-key")

    async def test_expense_requires_consumed_approval(self):
        with self.assertRaises(FinanceApprovalRequired):
            await self.service.add_entry(
                tenant_id=self.tenant, actor_id=self.actor, entry_type="expense",
                amount="50.00", category="办公费", idempotency_key="expense-1",
            )
        with self.assertRaises(FinanceApprovalRequired):
            await self.service.add_entry(
                tenant_id=self.tenant, actor_id=self.actor, entry_type="expense",
                amount="50.00", category="办公费", idempotency_key="expense-1",
                approval_id="not-approved",
            )
        self.grant_expense(amount="50.00")
        entry, replay = await self.service.add_entry(
            tenant_id=self.tenant, actor_id=self.actor, entry_type="expense",
            amount="50.00", category="办公费", idempotency_key="expense-1",
            approval_id="approval-1", entry_date="2026-12-05",
        )
        self.assertFalse(replay)
        self.assertEqual(entry.balance_after, Decimal("950.00"))
        # A replay must not need a second approval.
        replay_entry, replay = await self.service.add_entry(
            tenant_id=self.tenant, actor_id=self.actor, entry_type="expense",
            amount="50.00", category="办公费", idempotency_key="expense-1",
            approval_id="approval-1", entry_date="2026-12-05",
        )
        self.assertTrue(replay)
        self.assertEqual(replay_entry.entry_id, entry.entry_id)

    async def test_approval_parameters_are_bound_to_amount(self):
        self.grant_expense(amount="50.00")
        with self.assertRaises(FinanceApprovalRequired):
            await self.service.add_entry(
                tenant_id=self.tenant, actor_id=self.actor, entry_type="expense",
                amount="5000.00", category="办公费", idempotency_key="expense-tamper",
                approval_id="approval-1", entry_date="2026-12-05",
            )

    async def test_amount_precision_rejects_floats_and_extra_decimals(self):
        for bad in ("1.234", 1.5, "0", "-1.00", "NaN", "Infinity"):
            with self.assertRaises(FinanceValidationError, msg=str(bad)):
                await self.add_income(bad, f"bad-{bad}")

    async def test_proof_can_be_attached_later(self):
        self.grant_expense(amount="30.00")
        entry, _ = await self.service.add_entry(
            tenant_id=self.tenant, actor_id=self.actor, entry_type="expense",
            amount="30.00", category="办公费", idempotency_key="expense-proof",
            approval_id="approval-1", entry_date="2026-12-05",
        )
        self.assertIsNone(entry.proof_file_id)
        updated = await self.service.attach_proof(
            tenant_id=self.tenant, entry_id=entry.entry_id, proof_file_id="asset-1",
        )
        self.assertEqual(updated.proof_file_id, "asset-1")
        self.assertEqual(updated.proof_filename, "invoice.pdf")
        summary = await self.service.summary(tenant_id=self.tenant, month="2026-12")
        self.assertEqual(summary.proof_missing_count, 0)
        again = await self.service.attach_proof(
            tenant_id=self.tenant, entry_id=entry.entry_id, proof_file_id="asset-1",
        )
        self.assertEqual(again.proof_file_id, "asset-1")
        with self.assertRaises(FinanceConflict):
            await self.service.attach_proof(
                tenant_id=self.tenant, entry_id=entry.entry_id, proof_file_id="asset-2",
            )
        self.grant_expense(amount="40.00", approval_id="approval-2")
        second, _ = await self.service.add_entry(
            tenant_id=self.tenant, actor_id=self.actor, entry_type="expense",
            amount="40.00", category="办公费", idempotency_key="expense-proof-2",
            approval_id="approval-2", entry_date="2026-12-05",
        )
        with self.assertRaises(FinanceValidationError):
            await self.service.attach_proof(
                tenant_id=self.tenant, entry_id=second.entry_id, proof_file_id="missing",
            )

    async def test_unknown_proof_is_rejected_on_write(self):
        with self.assertRaises(FinanceValidationError):
            await self.add_income("10.00", "bad-proof", proof_file_id="missing")

    async def test_reversal_restores_balance_and_is_single_use(self):
        entry, _ = await self.add_income("88.00", "reversal-source")
        self.assertEqual((await self.service.get_ledger(tenant_id=self.tenant)).current_balance,
                         Decimal("1088.00"))
        reversal = await self.service.reverse_entry(
            tenant_id=self.tenant, actor_id=self.actor, entry_id=entry.entry_id,
            reason="重复记账", entry_date="2026-12-16",
        )
        self.assertEqual(reversal.entry_type, "expense")
        self.assertEqual(reversal.amount, Decimal("88.00"))
        self.assertEqual(reversal.reverses_entry_id, entry.entry_id)
        self.assertEqual(reversal.source, "reversal")
        self.assertEqual((await self.service.get_ledger(tenant_id=self.tenant)).current_balance,
                         Decimal("1000.00"))
        with self.assertRaises(FinanceConflict):
            await self.service.reverse_entry(
                tenant_id=self.tenant, actor_id=self.actor, entry_id=entry.entry_id,
            )
        original = await self.repository.get_entry(self.tenant, "main", entry.entry_id)
        self.assertEqual(original.amount, Decimal("88.00"))

    async def test_monthly_summary_matches_entries(self):
        await self.add_income("100.00", "nov", entry_date="2026-11-30")
        await self.add_income("2000.00", "dec-income", entry_date="2026-12-05",
                              category="服务费")
        self.grant_expense(amount="500.00", entry_date="2026-12-06")
        await self.service.add_entry(
            tenant_id=self.tenant, actor_id=self.actor, entry_type="expense",
            amount="500.00", category="办公费", entry_date="2026-12-06",
            idempotency_key="dec-expense", approval_id="approval-1",
        )
        summary = await self.service.summary(tenant_id=self.tenant, month="2026-12")
        self.assertEqual(summary.opening_balance, Decimal("1100.00"))
        self.assertEqual(summary.income, Decimal("2000.00"))
        self.assertEqual(summary.expense, Decimal("500.00"))
        self.assertEqual(summary.net, Decimal("1500.00"))
        self.assertEqual(summary.closing_balance, Decimal("2600.00"))
        self.assertEqual(summary.current_balance, Decimal("2600.00"))
        self.assertEqual(summary.entry_count, 2)
        self.assertEqual(summary.proof_missing_count, 2)
        pairs = {(item.category, item.entry_type): item.amount for item in summary.by_category}
        self.assertEqual(pairs[("服务费", "income")], Decimal("2000.00"))
        self.assertEqual(pairs[("办公费", "expense")], Decimal("500.00"))
        with self.assertRaises(FinanceValidationError):
            await self.service.summary(tenant_id=self.tenant, month="2026-13")

    async def test_list_entries_paginates_with_stable_cursor(self):
        for index, day in enumerate((1, 2, 3)):
            await self.add_income(f"{index + 1}.00", f"page-{index}",
                                  entry_date=f"2026-12-0{day}")
        first, has_more = await self.service.list_entries(
            tenant_id=self.tenant, limit=2,
        )
        self.assertTrue(has_more)
        self.assertEqual([row.entry_date.day for row in first], [3, 2])
        last = first[-1]
        second, has_more = await self.service.list_entries(
            tenant_id=self.tenant, limit=2,
            cursor=(last.entry_date, last.entry_id),
        )
        self.assertFalse(has_more)
        self.assertEqual([row.entry_date.day for row in second], [1])

    async def test_tenant_isolation(self):
        other = "tenant-b"
        await self.service.create_ledger(tenant_id=other, ledger_name="B 账本")
        self.assertEqual(len(await self.service.list_ledgers(tenant_id=self.tenant)), 1)
        self.assertEqual(len(await self.service.list_ledgers(tenant_id=other)), 1)
        entry, _ = await self.add_income("10.00", "tenant-a-entry")
        self.assertIsNone(await self.repository.get_entry(other, "main", entry.entry_id))
        with self.assertRaises(FinanceNotFound):
            await self.service.get_ledger(tenant_id=other, ledger_id="second")
        self.assertEqual(
            (await self.service.get_ledger(tenant_id=other)).tenant_id, other,
        )


if __name__ == "__main__":
    unittest.main()
