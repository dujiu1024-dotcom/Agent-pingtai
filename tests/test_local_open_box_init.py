"""P0-1：本地开箱初始化（tenant/owner + 并发预算 + 去硬编码路径）。

不连 PostgreSQL：用记录型连接验证幂等建租户与 owner 的 SQL 形状，
再用源码断言保证 Linux 上不再依赖 macOS 绝对路径。
"""
from __future__ import annotations

import unittest
from pathlib import Path

from agent_platform.identity.bootstrap import BootstrapError, ensure_local_owner

ROOT = Path(__file__).resolve().parents[1]


class _Cursor:
    def __init__(self, row):
        self._row = row

    async def fetchone(self):
        return self._row


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False


class _RecordingConnection:
    """最小化 AsyncConnection 替身，只记录 SQL 并回放固定查询结果。"""

    def __init__(self, *, tenant_created: bool, user_row, membership_status="active"):
        self.tenant_created = tenant_created
        self.user_row = user_row
        self.membership_status = membership_status
        self.calls: list[tuple[str, tuple | None]] = []

    def transaction(self):
        return _Transaction()

    async def execute(self, sql, params=None):
        normalized = " ".join(str(sql).split())
        self.calls.append((normalized, params))
        if "INSERT INTO platform_tenants" in normalized:
            return _Cursor({"tenant_id": params[0]} if self.tenant_created else None)
        if "SELECT user_id FROM platform_users" in normalized:
            return _Cursor(self.user_row)
        if "SELECT status FROM platform_tenant_memberships" in normalized:
            return _Cursor({"status": self.membership_status})
        return _Cursor(None)

    def sql(self) -> list[str]:
        return [sql for sql, _params in self.calls]


class EnsureLocalOwnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_database_provisions_tenant_owner_and_roles(self):
        connection = _RecordingConnection(tenant_created=True, user_row=None)

        user_id = await ensure_local_owner(
            connection, tenant_id="fde", email="Owner@Example.com",
            display_name="本地 Owner",
        )

        self.assertTrue(user_id)
        sql = connection.sql()
        self.assertTrue(any(s.startswith("INSERT INTO platform_tenants") for s in sql))
        self.assertTrue(any(s.startswith("INSERT INTO platform_users") for s in sql))
        self.assertTrue(any(s.startswith("INSERT INTO platform_tenant_memberships") for s in sql))
        self.assertTrue(any(s.startswith("INSERT INTO platform_roles") for s in sql))
        self.assertTrue(any(s.startswith("INSERT INTO platform_role_bindings") for s in sql))
        self.assertTrue(any("tenant.local_owner_provisioned" in s for s in sql))
        user_insert = next(
            params for s, params in connection.calls
            if s.startswith("INSERT INTO platform_users")
        )
        self.assertEqual(user_insert[2], "owner@example.com")

    async def test_second_start_is_idempotent_and_keeps_existing_credentials(self):
        connection = _RecordingConnection(
            tenant_created=False, user_row={"user_id": "00000000-0000-0000-0000-000000000001"},
        )

        await ensure_local_owner(
            connection, tenant_id="fde", email="owner@example.com",
        )

        sql = connection.sql()
        self.assertFalse(any(s.startswith("INSERT INTO platform_users") for s in sql))
        # 已经存在时不重复写审计噪音。
        self.assertFalse(any("tenant.local_owner_provisioned" in s for s in sql))
        self.assertTrue(any(s.startswith("INSERT INTO platform_tenant_memberships") for s in sql))

    async def test_suspended_membership_fails_fast(self):
        connection = _RecordingConnection(
            tenant_created=False,
            user_row={"user_id": "00000000-0000-0000-0000-000000000001"},
            membership_status="suspended",
        )

        with self.assertRaises(BootstrapError):
            await ensure_local_owner(
                connection, tenant_id="fde", email="owner@example.com",
            )


class NoHardcodedMachinePathTests(unittest.TestCase):
    def test_local_app_storage_root_is_repo_relative(self):
        source = (ROOT / "deploy" / "local_app.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/longyi", source)
        self.assertIn("LOCAL_OBJECT_STORAGE_DIR", source)
        self.assertIn('_repo_root / ".local-data" / "files"', source)

    def test_registry_tools_has_no_ledger_filesystem_path(self):
        source = (ROOT / "agent_platform" / "tools" / "registry_tools.py").read_text(
            encoding="utf-8",
        )
        self.assertNotIn("/Users/longyi", source)
        self.assertNotIn("LEDGER_ROOT", source)
        self.assertNotIn("_ledger_path", source)

    def test_local_startup_bootstraps_tenant_before_budget_seed(self):
        source = (ROOT / "agent_platform" / "production.py").read_text(encoding="utf-8")
        tenant_at = source.index("ensure_local_tenant_owner")
        budget_at = source.index('("queue", "default", 8)')
        self.assertLess(tenant_at, budget_at)
        self.assertIn('("worker_pool", "local", 4)', source)
        self.assertIn("ensure_local_owner(", source)


class QueueBudgetRegressionTests(unittest.TestCase):
    def test_both_per_run_concurrency_budgets_are_seeded(self):
        sql = (ROOT / "deploy" / "seed_concurrency_budgets.sql").read_text(encoding="utf-8")
        self.assertIn("('queue', 'default', 8)", sql)
        self.assertIn("('worker_pool', 'local', 4)", sql)
        self.assertIn(
            "ON CONFLICT (tenant_id, scope_type, scope_id, period_start) DO NOTHING",
            sql,
        )


if __name__ == "__main__":
    unittest.main()
