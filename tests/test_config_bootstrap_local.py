"""Configuration bootstrap tests: .env loading, origin allowlist, DSN normalisation.

Only standard-library modules are exercised so these tests run without
fastapi/psycopg/redis installed.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_platform import production_config
from agent_platform.production_config import (
    ProductionConfigurationError,
    export_database_url,
    load_env_file,
    load_production_settings,
    resolve_postgres_dsn,
    validate_allowed_origins,
)
from agent_platform.tools import registry_tools

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


class EnvFileLoadingTests(unittest.TestCase):
    def test_env_file_is_loaded_without_overriding_real_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text(
                "# local defaults\n"
                "\n"
                "AGENT_PLATFORM_DSN=postgresql://file@db/platform\n"
                "export ALLOWED_ORIGINS='http://localhost:3000'\n"
                "EXISTING=from-file\n",
                encoding="utf-8",
            )
            environ = {"EXISTING": "from-process"}

            loaded = load_env_file(env_file, environ)

        self.assertEqual(loaded, env_file)
        self.assertEqual(environ["AGENT_PLATFORM_DSN"], "postgresql://file@db/platform")
        self.assertEqual(environ["ALLOWED_ORIGINS"], "http://localhost:3000")
        # Real environment variables win over the file.
        self.assertEqual(environ["EXISTING"], "from-process")

    def test_missing_env_file_is_not_an_error(self):
        self.assertIsNone(load_env_file("/nonexistent/path/.env", {}))

    def test_invalid_variable_name_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("BAD NAME=value\n", encoding="utf-8")
            with self.assertRaisesRegex(ProductionConfigurationError, "invalid environment"):
                load_env_file(env_file, {})

    def test_default_env_file_points_at_repository_root(self):
        self.assertEqual(production_config._DEFAULT_ENV_FILE, REPOSITORY_ROOT / ".env")


class OriginAllowlistTests(unittest.TestCase):
    def test_loopback_http_matches_documented_local_sample(self):
        origins = validate_allowed_origins((
            "http://localhost:3000", "http://127.0.0.1:3000",
            "https://platform.example.com",
        ))
        self.assertEqual(origins, (
            "http://localhost:3000", "http://127.0.0.1:3000",
            "https://platform.example.com",
        ))

    def test_non_loopback_http_and_wildcards_are_rejected(self):
        for origin in (
            "http://platform.example.com",
            "https://*.example.com",
            "https://platform.example.com/path",
            "https://user@platform.example.com",
            "*",
        ):
            with self.subTest(origin=origin), self.assertRaisesRegex(
                ProductionConfigurationError, "exact HTTPS"
            ):
                validate_allowed_origins((origin,))

    def test_empty_allowlist_is_rejected(self):
        with self.assertRaisesRegex(ProductionConfigurationError, "at least one allowed origin"):
            validate_allowed_origins(())

    def test_local_settings_accept_the_env_example_origins(self):
        settings = load_production_settings({
            "DATABASE_URL": "postgresql://platform@db/platform",
            "REDIS_URL": "redis://redis:6379/0",
            "ALLOWED_ORIGINS": "http://localhost:3000,http://127.0.0.1:3000",
        })
        self.assertEqual(settings.allowed_origins, (
            "http://localhost:3000", "http://127.0.0.1:3000",
        ))

    def test_api_uses_the_shared_origin_validator(self):
        source = (REPOSITORY_ROOT / "agent_platform" / "api" / "app.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("validate_allowed_origins", source)
        self.assertNotIn("at least one exact HTTPS allowed_origin is required", source)


class DatabaseDsnNormalisationTests(unittest.TestCase):
    def test_postgres_variables_build_a_dsn(self):
        dsn = resolve_postgres_dsn({
            "POSTGRES_HOST": "127.0.0.1",
            "POSTGRES_PORT": "5432",
            "POSTGRES_DB": "agent platform",
            "POSTGRES_USER": "agent",
            "POSTGRES_PASSWORD": "p@ss/word",
        })
        self.assertEqual(
            dsn,
            "postgresql://agent:p%40ss%2Fword@127.0.0.1:5432/agent%20platform",
        )

    def test_database_url_is_the_normalised_alias(self):
        self.assertEqual(
            resolve_postgres_dsn({"DATABASE_URL": "postgresql://db/platform"}),
            "postgresql://db/platform",
        )
        self.assertEqual(
            resolve_postgres_dsn({"AGENT_PLATFORM_DSN": "postgresql://a/platform",
                                  "DATABASE_URL": "postgresql://b/platform"}),
            "postgresql://a/platform",
        )

    def test_missing_configuration_reports_every_supported_key(self):
        with self.assertRaises(ProductionConfigurationError) as raised:
            resolve_postgres_dsn({})
        message = str(raised.exception)
        for key in ("AGENT_PLATFORM_DSN", "DATABASE_URL", "POSTGRES_HOST"):
            self.assertIn(key, message)

    def test_export_publishes_database_url_only_once(self):
        environ: dict[str, str] = {}
        export_database_url("postgresql://resolved/platform", environ)
        self.assertEqual(environ["DATABASE_URL"], "postgresql://resolved/platform")

        existing = {"DATABASE_URL": "postgresql://explicit/platform"}
        export_database_url("postgresql://resolved/platform", existing)
        self.assertEqual(existing["DATABASE_URL"], "postgresql://explicit/platform")

    def test_registry_tool_dsn_accepts_platform_dsn_and_database_url(self):
        with patch.dict(os.environ, {"AGENT_PLATFORM_DSN": "postgresql://a/platform"},
                        clear=True):
            self.assertEqual(registry_tools._dsn(), "postgresql://a/platform")
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://b/platform"}, clear=True):
            self.assertEqual(registry_tools._dsn(), "postgresql://b/platform")
        with patch.dict(os.environ, {
            "POSTGRES_HOST": "db", "POSTGRES_DB": "platform",
            "POSTGRES_USER": "agent", "POSTGRES_PASSWORD": "secret",
        }, clear=True):
            self.assertIn("postgresql://agent:secret@db:5432/platform", registry_tools._dsn())

    def test_registry_tool_dsn_reports_actionable_error(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "AGENT_PLATFORM_DSN") as raised:
                registry_tools._dsn()
        self.assertNotIn("DATABASE_URL not configured", str(raised.exception))
        self.assertIn("POSTGRES_HOST", str(raised.exception))


class HardcodedPathTests(unittest.TestCase):
    def test_no_macos_home_paths_remain_in_bootstrap_or_tools(self):
        for relative in (
            "deploy/local_app.py",
            "agent_platform/tools/registry_tools.py",
        ):
            with self.subTest(path=relative):
                source = (REPOSITORY_ROOT / relative).read_text(encoding="utf-8")
                self.assertNotIn("/Users/longyi", source)

    def test_local_storage_root_is_configurable(self):
        source = (REPOSITORY_ROOT / "deploy" / "local_app.py").read_text(encoding="utf-8")
        self.assertIn("LOCAL_OBJECT_STORAGE_DIR", source)
        self.assertIn(".local-data", source)

    def test_ledger_root_defaults_inside_the_repository(self):
        self.assertTrue(registry_tools.LEDGER_ROOT)
        self.assertNotIn("/Users/", registry_tools.LEDGER_ROOT)
        configured = os.environ.get("LEDGER_ROOT", "").strip()
        if configured:
            self.assertEqual(registry_tools.LEDGER_ROOT, configured)
        else:
            self.assertIn(".local-data", registry_tools.LEDGER_ROOT)


if __name__ == "__main__":
    unittest.main()
