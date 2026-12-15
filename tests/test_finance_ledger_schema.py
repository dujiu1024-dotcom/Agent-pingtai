"""Finance ledger schema: checksum sidecar plus optional real-PostgreSQL checks.

The DDL-level assertions and the ledger tool round trip need a migrated database
and are enabled only with ``AGENT_PLATFORM_TEST_DSN`` (same switch as the other
PostgreSQL integration tests in this suite).
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import unittest
from pathlib import Path
from uuid import uuid4

MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "agent_platform" / "storage" / "postgres" / "111_finance_ledger.sql"
)
DSN = os.environ.get("AGENT_PLATFORM_TEST_DSN")


class FinanceLedgerMigrationSidecarTests(unittest.TestCase):
    def test_migration_has_matching_sha256_sidecar(self):
        self.assertTrue(MIGRATION.is_file(), f"missing migration {MIGRATION}")
        sidecar = MIGRATION.with_name(f"{MIGRATION.name}.sha256")
        self.assertTrue(sidecar.is_file(), f"missing checksum sidecar {sidecar.name}")
        expected = sidecar.read_text(encoding="ascii").split()[0]
        actual = hashlib.sha256(MIGRATION.read_bytes()).hexdigest()
        self.assertEqual(expected.lower(), actual)

    def test_migration_only_adds_finance_objects(self):
        sql = MIGRATION.read_text(encoding="utf-8").lower()
        for table in ("platform_finance_ledger", "platform_finance_entries"):
            self.assertIn(f"create table if not exists {table}", sql)
        self.assertIn("platform_finance_entries_balance", sql)


@unittest.skipUnless(DSN, "AGENT_PLATFORM_TEST_DSN is not configured")
class FinanceLedgerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    """空库全量迁移后 ledger_create → ledger_add_entry → ledger_query 全链路。"""

    async def asyncSetUp(self) -> None:
        import psycopg
        from psycopg.rows import dict_row

        # handlers 的 _dsn() 通过统一 DSN 链读取进程环境；本测试显式指向测试库。
        self._previous = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = DSN
        self._connect = psycopg.AsyncConnection.connect
        self._dict_row = dict_row
        self.tenant_id = f"ledger-test-{uuid4().hex[:12]}"
        self.ledger_id = "main"
        self.asset_id = str(uuid4())
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            await conn.execute(
                "INSERT INTO platform_tenants (tenant_id, display_name) VALUES (%s, %s)",
                (self.tenant_id, "ledger test tenant"),
            )
            # 验收前置：proof_file_id 必须在 platform_file_assets 中存在。
            await conn.execute(
                """INSERT INTO platform_file_assets
                   (tenant_id, asset_id, owner_id, object_key, filename, media_type,
                    size_bytes, sha256, status)
                   VALUES (%s, %s::uuid, 'owner-1', %s, 'invoice.pdf',
                           'application/pdf', 1024, %s, 'available')""",
                (self.tenant_id, self.asset_id, f"{self.tenant_id}/invoice.pdf", "a" * 64),
            )
            await conn.commit()

    async def asyncTearDown(self) -> None:
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            await conn.execute(
                "DELETE FROM platform_finance_entries WHERE tenant_id=%s",
                (self.tenant_id,),
            )
            await conn.execute(
                "DELETE FROM platform_finance_ledger WHERE tenant_id=%s",
                (self.tenant_id,),
            )
            await conn.execute(
                "DELETE FROM platform_file_assets WHERE tenant_id=%s",
                (self.tenant_id,),
            )
            # platform_tool_audit 是 append-only（触发器禁止删除），审计行会一直
            # 引用本租户，因此保留唯一测试租户，只清理业务数据。
            await conn.commit()
        if self._previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = self._previous

    async def test_ledger_create_add_entry_query_round_trip(self):
        from agent_platform.tools.registry_tools import (
            _ledger_add_entry_handler,
            _ledger_create_handler,
            _ledger_query_handler,
        )

        created = await _ledger_create_handler({
            "_tenant_id": self.tenant_id, "ledger_id": self.ledger_id,
            "name": "验收账本", "currency": "CNY",
        })
        self.assertEqual(created["status"], "created")
        self.assertEqual(created["ledger"]["current_balance"], "0.00")

        # 触发器：支出 100、收入 250.50 → 余额 150.50
        expense = await _ledger_add_entry_handler({
            "_tenant_id": self.tenant_id, "ledger_id": self.ledger_id,
            "entry_type": "expense", "amount": "100", "category": "办公费",
            "description": "键盘", "proof_file_id": self.asset_id,
        })
        self.assertEqual(expense["balance_after"], "-100.00")
        income = await _ledger_add_entry_handler({
            "_tenant_id": self.tenant_id, "ledger_id": self.ledger_id,
            "entry_type": "income", "amount": "250.50", "category": "服务费",
            "proof_file_id": self.asset_id,
        })
        self.assertEqual(income["balance_after"], "150.50")

        queried = await _ledger_query_handler({
            "_tenant_id": self.tenant_id, "ledger_id": self.ledger_id,
        })
        self.assertEqual(queried["status"], "ok")
        self.assertEqual(queried["ledger"]["current_balance"], "150.50")
        self.assertEqual(len(queried["entries"]), 2)
        self.assertTrue(all(row["proof_filename"] == "invoice.pdf" for row in queried["entries"]))

        # 凭证不存在时必须拒绝（应用层门禁）。
        with self.assertRaises(ValueError):
            await _ledger_add_entry_handler({
                "_tenant_id": self.tenant_id, "ledger_id": self.ledger_id,
                "entry_type": "income", "amount": "1", "category": "服务费",
                "proof_file_id": str(uuid4()),
            })

    async def test_delete_entry_rolls_balance_back(self):
        from agent_platform.tools.registry_tools import (
            _ledger_add_entry_handler,
            _ledger_create_handler,
        )

        await _ledger_create_handler({
            "_tenant_id": self.tenant_id, "ledger_id": self.ledger_id,
            "name": "删账本",
        })
        entry = await _ledger_add_entry_handler({
            "_tenant_id": self.tenant_id, "ledger_id": self.ledger_id,
            "entry_type": "income", "amount": "88.00", "category": "服务费",
            "proof_file_id": self.asset_id,
        })
        self.assertEqual(entry["balance_after"], "88.00")
        async with await self._connect(DSN, row_factory=self._dict_row) as conn:
            await conn.execute(
                "DELETE FROM platform_finance_entries WHERE tenant_id=%s AND entry_id=%s::uuid",
                (self.tenant_id, entry["entry_id"]),
            )
            cur = await conn.execute(
                "SELECT current_balance FROM platform_finance_ledger "
                "WHERE tenant_id=%s AND ledger_id=%s",
                (self.tenant_id, self.ledger_id),
            )
            row = await cur.fetchone()
        self.assertEqual(str(row["current_balance"]), "0.00")


if __name__ == "__main__":
    unittest.main()
