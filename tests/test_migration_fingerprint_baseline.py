"""Tests for the migration fingerprint gate: sidecars plus frozen duplicate baseline."""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS = ROOT / "agent_platform" / "storage" / "postgres"
BASELINE = MIGRATIONS / "migration_duplicates.baseline.json"


def _load_validator():
    spec = importlib.util.spec_from_file_location(
        "validate_migrations_under_test", ROOT / "scripts" / "validate_migrations.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


validator = _load_validator()


def _write_migration(directory: Path, name: str, body: str = "SELECT 1;\n") -> None:
    (directory / name).write_text(body, encoding="utf-8")


def _write_sidecar(directory: Path, name: str) -> None:
    import hashlib

    digest = hashlib.sha256((directory / name).read_bytes()).hexdigest()
    (directory / f"{name}.sha256").write_text(f"{digest}  {name}\n", encoding="ascii")


class BaselineFileTests(unittest.TestCase):
    def test_baseline_is_frozen_inventory_of_26_groups(self) -> None:
        data = json.loads(BASELINE.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["duplicate_group_count"], 26)
        self.assertEqual(len(data["duplicates"]), 26)

    def test_baseline_loader_rejects_wrong_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baseline.json"
            path.write_text('{"version": 2, "duplicates": {}}', encoding="utf-8")
            with self.assertRaises(ValueError):
                validator.load_duplicate_baseline(path)


class RepositoryMigrationTests(unittest.TestCase):
    def test_repository_migrations_pass_with_baseline(self) -> None:
        baseline = validator.load_duplicate_baseline(BASELINE)
        report = validator.validate_migrations(MIGRATIONS, baseline)
        self.assertEqual(report["issues"], [])
        self.assertTrue(report["valid"])
        self.assertEqual(report["migration_count"], report["verified_checksum_count"])
        self.assertEqual(report["duplicate_group_count"], 26)
        self.assertEqual(report["accepted_duplicate_group_count"], 26)

    def test_without_baseline_duplicates_are_issues(self) -> None:
        report = validator.validate_migrations(MIGRATIONS)
        self.assertFalse(report["valid"])
        self.assertEqual(len(report["issues"]), 26)
        self.assertEqual({issue["code"] for issue in report["issues"]}, {"duplicate_number"})


class GateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.directory = Path(self._tmp.name)
        self.baseline_path = self.directory / "baseline.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _baseline(self, duplicates: dict[str, list[str]]) -> dict[str, set[str]]:
        self.baseline_path.write_text(
            json.dumps({"version": 1, "duplicates": duplicates}), encoding="utf-8"
        )
        return validator.load_duplicate_baseline(self.baseline_path)

    def test_missing_sidecar_fails(self) -> None:
        _write_migration(self.directory, "001_init.sql")
        report = validator.validate_migrations(self.directory, {})
        self.assertFalse(report["valid"])
        self.assertEqual(report["issues"][0]["code"], "missing_checksum")
        self.assertEqual(report["issues"][0]["path"], "001_init.sql.sha256")

    def test_checksum_mismatch_fails(self) -> None:
        _write_migration(self.directory, "001_init.sql")
        (self.directory / "001_init.sql.sha256").write_text("0" * 64 + "\n", encoding="ascii")
        report = validator.validate_migrations(self.directory, {})
        self.assertEqual([issue["code"] for issue in report["issues"]], ["checksum_mismatch"])

    def test_new_duplicate_number_fails(self) -> None:
        for name in ("001_a.sql", "001_b.sql"):
            _write_migration(self.directory, name)
            _write_sidecar(self.directory, name)
        report = validator.validate_migrations(self.directory, self._baseline({}))
        self.assertFalse(report["valid"])
        self.assertEqual([issue["code"] for issue in report["issues"]], ["duplicate_number_new"])

    def test_growing_a_known_group_fails(self) -> None:
        names = ("001_a.sql", "001_b.sql", "001_c.sql")
        for name in names:
            _write_migration(self.directory, name)
            _write_sidecar(self.directory, name)
        report = validator.validate_migrations(
            self.directory, self._baseline({"001": ["001_a.sql", "001_b.sql"]})
        )
        self.assertFalse(report["valid"])
        self.assertEqual([issue["code"] for issue in report["issues"]], ["duplicate_number_grew"])

    def test_stale_baseline_entry_fails(self) -> None:
        for name in ("001_a.sql", "002_init.sql"):
            _write_migration(self.directory, name)
            _write_sidecar(self.directory, name)
        report = validator.validate_migrations(
            self.directory, self._baseline({"003": ["003_a.sql", "003_b.sql"]})
        )
        self.assertFalse(report["valid"])
        self.assertEqual([issue["code"] for issue in report["issues"]], ["duplicate_baseline_stale"])

    def test_matching_baseline_passes(self) -> None:
        for name in ("001_a.sql", "001_b.sql"):
            _write_migration(self.directory, name)
            _write_sidecar(self.directory, name)
        report = validator.validate_migrations(
            self.directory, self._baseline({"001": ["001_a.sql", "001_b.sql"]})
        )
        self.assertTrue(report["valid"])
        self.assertEqual(report["accepted_duplicate_groups"], ["001"])


if __name__ == "__main__":
    unittest.main()
