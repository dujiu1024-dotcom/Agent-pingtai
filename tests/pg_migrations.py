"""Replay SQL migrations on a clean schema for integration fixtures.

The deployment runner applies every migration exactly once and records it in
``platform_schema_migrations``. Integration fixtures cannot use that ledger, so
they replay the whole directory. Replaying historical DDL on a database that
still holds rows written by newer code fails for reasons unrelated to the code
under test: narrowed CHECK constraints are re-validated against newer enum
values, columns added by later migrations lose their defaults, and count-based
assertions see rows left behind by earlier test classes.

Resetting the schema first makes every fixture start from exactly the state the
runner produces on a fresh install, which is the only state the migration set is
defined for.
"""
from __future__ import annotations

from pathlib import Path

MIGRATION_DIR = Path("agent_platform/storage/postgres")


async def reset_schema(connection) -> None:
    """Drop and recreate the application schema (extensions are re-created by 001)."""
    await connection.execute("DROP SCHEMA IF EXISTS public CASCADE")
    await connection.execute("CREATE SCHEMA public")


async def apply_migrations(connection, directory: Path = MIGRATION_DIR) -> None:
    for migration_path in sorted(directory.glob("*.sql")):
        await connection.execute(migration_path.read_text(encoding="utf-8"), prepare=False)


async def reset_and_apply_migrations(connection, directory: Path = MIGRATION_DIR) -> None:
    await reset_schema(connection)
    await apply_migrations(connection, directory)
