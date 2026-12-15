"""B1-09: one env-file loader, one DSN chain, one origin parser."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent_platform.configuration.environment import (
    ENV_FILE_PRIORITY,
    exact_origin,
    explicit_postgres_dsn,
    load_env_files,
    parse_allowed_origins,
    parse_env_file,
    postgres_dsn,
    redis_url,
    require_https_origin,
)
from agent_platform.production_config import (
    ProductionConfigurationError,
    load_production_settings,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "deploy" / ".env.example"


class PostgresDsnChainTests(unittest.TestCase):
    def test_documented_priority_order(self):
        env = {
            "AGENT_PLATFORM_DSN": "postgresql://a/db",
            "DATABASE_URL": "postgresql://b/db",
            "FDE_DATABASE_URL": "postgresql://c/db",
        }
        self.assertEqual(postgres_dsn(env), "postgresql://a/db")
        self.assertEqual(explicit_postgres_dsn(env), "postgresql://a/db")
        env.pop("AGENT_PLATFORM_DSN")
        self.assertEqual(postgres_dsn(env), "postgresql://b/db")
        env.pop("DATABASE_URL")
        self.assertEqual(postgres_dsn(env), "postgresql://c/db")

    def test_component_fallback_quotes_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            secret = Path(directory) / "postgres"
            secret.write_text("p@ss/word", encoding="utf-8")
            dsn = postgres_dsn({
                "POSTGRES_HOST": "127.0.0.1",
                "POSTGRES_DB": "agent platform",
                "POSTGRES_USER": "agent",
                "POSTGRES_PASSWORD_FILE": str(secret),
            })
        self.assertEqual(
            dsn, "postgresql://agent:p%40ss%2Fword@127.0.0.1:5432/agent%20platform",
        )

    def test_missing_configuration_returns_empty_string(self):
        self.assertEqual(postgres_dsn({}), "")
        self.assertEqual(redis_url({}), "")

    def test_invalid_components_raise(self):
        base = {
            "POSTGRES_HOST": "db", "POSTGRES_DB": "db", "POSTGRES_USER": "u",
            "POSTGRES_PASSWORD": "p",
        }
        with self.assertRaises(ValueError):
            postgres_dsn({**base, "POSTGRES_PORT": "70000"})
        with self.assertRaises(ValueError):
            postgres_dsn({**base, "POSTGRES_PASSWORD_FILE": "/etc/missing"})
        with self.assertRaises(ValueError):
            redis_url({"REDIS_HOST": "r", "REDIS_PASSWORD": "p", "REDIS_DB": "x"})


class EnvFileLoadingTests(unittest.TestCase):
    def test_priority_and_process_environment_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env.prod").write_text("A=prod\nB=prod\n", encoding="utf-8")
            (root / ".env.dev").write_text("A=dev\nC=dev\n", encoding="utf-8")
            (root / ".env").write_text("A=base\nD=base\n", encoding="utf-8")
            environ = {"A": "shell"}
            loaded = load_env_files(environ=environ, root=root)
        self.assertEqual(loaded, ENV_FILE_PRIORITY)
        self.assertEqual(environ["A"], "shell")
        self.assertEqual(environ["B"], "prod")
        self.assertEqual(environ["C"], "dev")
        self.assertEqual(environ["D"], "base")

    def test_parse_env_file_ignores_comments_and_empty_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("# comment\n\nA=1\nB=\nC=two words\n", encoding="utf-8")
            self.assertEqual(parse_env_file(path), {"A": "1", "C": "two words"})


class OriginParsingTests(unittest.TestCase):
    def test_exact_https_only_by_default(self):
        self.assertEqual(
            parse_allowed_origins("https://a.example.com, https://B.example.com"),
            ("https://a.example.com", "https://b.example.com"),
        )
        for bad in ("http://a.example.com", "https://*.example.com",
                    "https://a.example.com/path", "https://user@a.example.com"):
            with self.subTest(origin=bad), self.assertRaises(ValueError):
                require_https_origin(bad)

    def test_loopback_http_requires_explicit_opt_in(self):
        with self.assertRaises(ValueError):
            require_https_origin("http://localhost:8010")
        self.assertEqual(
            require_https_origin("http://localhost:8010", allow_localhost_http=True),
            "http://localhost:8010",
        )
        # 非回环地址即使允许本机 HTTP 也必须 HTTPS。
        with self.assertRaises(ValueError):
            require_https_origin("http://console.example.com", allow_localhost_http=True)

    def test_exact_origin_normalizes_scheme_and_host(self):
        self.assertEqual(exact_origin("https://Console.Example.com"), "https://console.example.com")
        self.assertEqual(exact_origin("http://127.0.0.1:8010"), "http://127.0.0.1:8010")


class DeployEnvExampleTests(unittest.TestCase):
    def test_example_file_satisfies_production_settings(self):
        values = parse_env_file(EXAMPLE)
        self.assertIn("POSTGRES_HOST", values)
        self.assertTrue(values.get("REDIS_HOST") or values.get("REDIS_URL"))
        self.assertIn("ALLOWED_ORIGINS", values)
        settings = load_production_settings(values)
        self.assertIn("@127.0.0.1:5432/agent_platform", settings.postgres_dsn)
        self.assertTrue(settings.redis_url.startswith("redis://"))
        self.assertTrue(all(origin.startswith("http") for origin in settings.allowed_origins))

    def test_old_example_shape_still_fails_fast(self):
        # 回归：只有 POSTGRES_* 端口/密码、没有 host 或 redis 时必须报错，
        # 这样 .env.example 缺项不会再被静默带到运行期。
        with self.assertRaises(ProductionConfigurationError):
            load_production_settings({
                "POSTGRES_DB": "agent_platform",
                "POSTGRES_USER": "agent_platform",
                "POSTGRES_PASSWORD": "secret",
                "REDIS_PASSWORD": "secret",
                "ALLOWED_ORIGINS": "https://console.example.com",
            })


class SingleImplementationSourceTests(unittest.TestCase):
    def test_cors_validation_is_delegated_to_one_module(self):
        root = Path(__file__).resolve().parents[1]
        app_source = (root / "agent_platform" / "api" / "app.py").read_text(encoding="utf-8")
        http_source = (root / "agent_platform" / "identity" / "http.py").read_text(encoding="utf-8")
        config_source = (root / "agent_platform" / "production_config.py").read_text(encoding="utf-8")
        for source in (app_source, http_source, config_source):
            self.assertIn("agent_platform.configuration.environment", source)
        self.assertNotIn("parsed.scheme != \"https\"", app_source)


if __name__ == "__main__":
    unittest.main()
