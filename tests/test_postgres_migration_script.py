from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "migrate_postgres.sh"


class PostgresMigrationScriptTests(unittest.TestCase):
    def test_migration_and_checksum_ledger_share_one_transaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            migrations = base / "migrations"
            migrations.mkdir()
            (migrations / "001_atomicity_probe.sql").write_text(
                "-- migration comment\nBEGIN;\n"
                "CREATE TABLE atomicity_probe (id integer);\n"
                "CREATE FUNCTION atomicity_probe_fn() RETURNS void AS $fn$\n"
                "BEGIN;\nPERFORM 1;\nEND;\n$fn$ LANGUAGE plpgsql;\n"
                "COMMIT;\n",
                encoding="utf-8",
            )
            fake_bin = base / "bin"
            fake_bin.mkdir()
            capture = base / "captured"
            fake_psql = fake_bin / "psql"
            fake_psql.write_text(
                "#!/usr/bin/env bash\n"
                'set -euo pipefail\n'
                'mkdir -p "$CAPTURE_DIR"\n'
                'cp -R "$(dirname "$6")" "$CAPTURE_DIR/runner-dir"\n',
                encoding="utf-8",
            )
            fake_psql.chmod(0o755)
            env = os.environ.copy()
            env.update({
                "PG_DSN": "postgresql://unused",
                "MIGRATION_DIR": str(migrations),
                "CAPTURE_DIR": str(capture),
                "PATH": f"{fake_bin}:{env['PATH']}",
            })

            completed = subprocess.run(
                ["bash", str(RUNNER)], cwd=ROOT, env=env,
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)

            runner_file = capture / "runner-dir" / "runner.sql"
            runner_sql = runner_file.read_text(encoding="utf-8")
            prepared_file = next(
                path for path in (capture / "runner-dir").glob("*.sql")
                if path.name != "runner.sql"
            )
            prepared_sql = prepared_file.read_text(encoding="utf-8")

            self.assertTrue(prepared_sql.startswith("-- migration comment\nCREATE TABLE"))
            self.assertNotIn("\nCOMMIT;\n", prepared_sql)
            self.assertIn("CREATE FUNCTION atomicity_probe_fn()", prepared_sql)
            self.assertIn("\nBEGIN;\nPERFORM 1;", prepared_sql)
            begin = runner_sql.index("  BEGIN;")
            include = runner_sql.index("  \\i '", begin)
            ledger = runner_sql.index("INSERT INTO platform_schema_migrations", include)
            commit = runner_sql.index("  COMMIT;", ledger)
            self.assertLess(begin, include)
            self.assertLess(include, ledger)
            self.assertLess(ledger, commit)

    def test_rejects_unexpected_migration_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            migrations = base / "migrations"
            migrations.mkdir()
            (migrations / "unsafe name.sql").write_text(
                "CREATE TABLE should_not_run (id integer);\n", encoding="utf-8"
            )
            # 脚本启动时会 command -v psql，这里只验文件名闸门，
            # 用一个桩 psql 让校验走到文件名分支，避免依赖宿主机 psql。
            fake_bin = base / "bin"
            fake_bin.mkdir()
            fake_psql = fake_bin / "psql"
            fake_psql.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            fake_psql.chmod(0o755)
            env = os.environ.copy()
            env.update({
                "PG_DSN": "postgresql://unused",
                "MIGRATION_DIR": str(migrations),
                "PATH": f"{fake_bin}:{env['PATH']}",
            })
            completed = subprocess.run(
                ["bash", str(RUNNER)], cwd=ROOT, env=env,
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(completed.returncode, 2)
            self.assertIn("invalid migration filename", completed.stderr)


if __name__ == "__main__":
    unittest.main()
