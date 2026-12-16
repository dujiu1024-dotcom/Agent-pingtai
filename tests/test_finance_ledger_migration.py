"""Checksum and content checks for the B2-05 finance ledger migrations."""
from __future__ import annotations

import hashlib
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POSTGRES = ROOT / "agent_platform" / "storage" / "postgres"
BASELINE = POSTGRES / "migration_duplicates.baseline.json"
VALIDATOR = ROOT / "scripts" / "validate_migrations.py"

LEDGER = POSTGRES / "111_finance_ledger.sql"
HARDENING = POSTGRES / "114_company_finance_ledger.sql"


def _load_validator():
    spec = importlib.util.spec_from_file_location("validate_migrations", VALIDATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FinanceLedgerMigrationTests(unittest.TestCase):
    def test_sidecars_match(self):
        for migration in (LEDGER, HARDENING):
            self.assertTrue(migration.is_file(), f"missing {migration.name}")
            sidecar = migration.with_name(f"{migration.name}.sha256")
            expected = sidecar.read_text(encoding="ascii").split()[0]
            actual = hashlib.sha256(migration.read_bytes()).hexdigest()
            self.assertEqual(expected.lower(), actual, migration.name)

    def test_hardening_adds_contract_columns_without_rewriting_history(self):
        sql = HARDENING.read_text(encoding="utf-8").lower()
        for fragment in (
            "add column if not exists opening_balance",
            "alter column proof_file_id drop not null",
            "add column if not exists idempotency_key",
            "add column if not exists reverses_entry_id",
            "add column if not exists approval_id",
            "uq_finance_entries_idempotency",
            "uq_finance_entries_reverses",
            "idx_finance_entries_approval",
            "platform_finance_entries_proof_only",
            "before update on platform_finance_entries",
            "finance.read",
            "finance.write",
            "finance.approve",
        ):
            self.assertIn(fragment, sql)
        self.assertNotIn("drop table", sql)
        self.assertNotIn("insert into platform_usage_ledger", sql)
        self.assertNotIn("update platform_usage_ledger", sql)

    def test_whole_migration_tree_still_validates(self):
        module = _load_validator()
        baseline = module.load_duplicate_baseline(BASELINE)
        report = module.validate_migrations(POSTGRES, baseline)
        self.assertTrue(report["valid"], report["issues"])
        self.assertEqual(
            report["migration_count"], report["verified_checksum_count"],
        )
        paths = {item["path"] for item in report["checksums"]}
        self.assertIn(HARDENING.name, paths)


if __name__ == "__main__":
    unittest.main()
