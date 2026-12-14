"""Strict environment parsing shared by the production API and worker entrypoints."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, MutableMapping, Sequence
from urllib.parse import quote, urlsplit

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_ENV_FILE = _REPOSITORY_ROOT / ".env"
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


class ProductionConfigurationError(ValueError):
    """Raised when a production process cannot be safely configured."""


def load_env_file(
    path: str | os.PathLike[str] | None = None,
    environ: MutableMapping[str, str] | None = None,
    *,
    override: bool = False,
) -> Path | None:
    """Load a ``.env`` file without expanding variables or overriding real env.

    Start-up entrypoints call this before reading configuration so a fresh
    checkout works from the documented ``.env.example`` template. Missing files
    are not an error: container deployments inject variables directly.
    """
    env = os.environ if environ is None else environ
    target = Path(path) if path is not None else _DEFAULT_ENV_FILE
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ProductionConfigurationError(f"cannot read env file: {target}") from exc
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not key:
            continue
        if not all(char.isalnum() or char in "._-" for char in key):
            raise ProductionConfigurationError(
                f"invalid environment variable name in env file: {key!r}"
            )
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if override or key not in env:
            env[key] = value
    return target


def validate_allowed_origins(origins: Sequence[str]) -> tuple[str, ...]:
    """Validate the single browser Origin allowlist shared by API and config.

    Non-loopback origins must be exact HTTPS origins. Loopback hosts may use
    HTTP so laptop-local development matches the ``.env.example`` sample
    (``http://localhost:3000``) instead of crashing at import time.
    """
    cleaned = tuple(origin.strip() for origin in origins if origin and origin.strip())
    if not cleaned:
        raise ProductionConfigurationError(
            "at least one allowed origin is required; set ALLOWED_ORIGINS"
        )
    for origin in cleaned:
        try:
            parsed = urlsplit(origin)
            host = parsed.hostname or ""
            is_loopback = host in _LOOPBACK_HOSTS
            valid = (
                bool(host)
                and parsed.username is None
                and parsed.password is None
                and not parsed.path
                and not parsed.query
                and not parsed.fragment
                and "*" not in parsed.netloc
                and (parsed.scheme == "https" or (is_loopback and parsed.scheme == "http"))
            )
        except ValueError:
            valid = False
        if not valid:
            raise ProductionConfigurationError(
                "ALLOWED_ORIGINS must contain exact HTTPS origins "
                "(http:// is only allowed for loopback hosts)"
            )
    return cleaned


def resolve_postgres_dsn(environ: Mapping[str, str] | None = None) -> str:
    """Resolve one PostgreSQL DSN from the supported environment variables."""
    env = os.environ if environ is None else environ
    postgres_dsn = env.get("AGENT_PLATFORM_DSN", "").strip() or env.get(
        "DATABASE_URL", ""
    ).strip()
    if postgres_dsn:
        return postgres_dsn
    host = env.get("POSTGRES_HOST", "").strip()
    database = env.get("POSTGRES_DB", "").strip()
    username = env.get("POSTGRES_USER", "").strip()
    if not all((host, database, username)):
        raise ProductionConfigurationError(
            "missing required configuration: AGENT_PLATFORM_DSN or "
            "DATABASE_URL, or POSTGRES_HOST/POSTGRES_DB/POSTGRES_USER"
        )
    password = _secret(
        env, value_key="POSTGRES_PASSWORD", file_key="POSTGRES_PASSWORD_FILE"
    )
    port = env.get("POSTGRES_PORT", "5432").strip()
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ProductionConfigurationError("POSTGRES_PORT must be between 1 and 65535")
    return (
        f"postgresql://{quote(username, safe='')}:{quote(password, safe='')}"
        f"@{host}:{port}/{quote(database, safe='')}"
    )


def export_database_url(dsn: str, environ: MutableMapping[str, str] | None = None) -> str:
    """Publish the resolved DSN as ``DATABASE_URL`` for legacy consumers.

    Registry tool handlers and deployment helpers historically read
    ``DATABASE_URL`` directly. Normalising here keeps one DSN source instead of
    surfacing ``DATABASE_URL not configured`` to a model as a tool result.
    """
    env = os.environ if environ is None else environ
    if dsn and not env.get("DATABASE_URL", "").strip():
        env["DATABASE_URL"] = dsn
    return dsn


def _secret(environ: Mapping[str, str], *, value_key: str, file_key: str) -> str:
    direct = environ.get(value_key, "").strip()
    secret_file = environ.get(file_key, "").strip()
    if direct and secret_file:
        raise ProductionConfigurationError(
            f"configure only one of {value_key} or {file_key}"
        )
    if secret_file:
        try:
            direct = Path(secret_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ProductionConfigurationError(
                f"cannot read required secret file configured by {file_key}"
            ) from exc
    if not direct:
        raise ProductionConfigurationError(
            f"missing required configuration: {value_key} or {file_key}"
        )
    return direct


@dataclass(frozen=True)
class ProductionSettings:
    postgres_dsn: str
    redis_url: str
    allowed_origins: tuple[str, ...]


_AUTH_SECRET_KEYS = (
    "SECRET_KEY",
    "AUTH_SECRET",
    "AUTH_SECRET_KEY",
    "JWT_SECRET",
    "JWT_SECRET_KEY",
    "SESSION_SECRET",
    "SESSION_SECRET_KEY",
    "TOKEN_SIGNING_KEY",
    "COOKIE_SIGNING_KEY",
    "CSRF_SECRET",
)
_INSECURE_SECRET_VALUES = {
    "secret", "secret-key", "secret_key", "changeme", "change-me", "change_me",
    "password", "default", "dev", "development", "test", "example",
    "example-secret", "your-secret", "your-secret-key", "your-secret-here",
    "replace-me", "replace_me", "insecure", "supersecret", "jwt-secret",
}
_FALSE_VALUES = {"0", "false", "no", "off"}
_TRUE_VALUES = {"1", "true", "yes", "on"}


def validate_production_security_config(env: Mapping[str, str] | None = None) -> None:
    """Reject authentication bypasses and placeholder signing secrets at boot."""
    env = os.environ if env is None else env
    auth_enabled = env.get("AUTH_ENABLED")
    if auth_enabled is not None:
        value = auth_enabled.strip().lower()
        if value not in _TRUE_VALUES:
            raise ProductionConfigurationError(
                "AUTH_ENABLED must be true in the production composition"
            )

    for key in ("CSRF_ENABLED", "CSRF_PROTECTION_ENABLED",
                "AUTH_VALIDATION_ENABLED", "AUTHORIZATION_VALIDATION_ENABLED",
                "TOKEN_VALIDATION_ENABLED"):
        raw = env.get(key)
        if raw is not None and raw.strip().lower() in _FALSE_VALUES:
            raise ProductionConfigurationError(
                f"{key}=false is forbidden in production"
            )
        if raw is not None and raw.strip().lower() not in _TRUE_VALUES | _FALSE_VALUES:
            raise ProductionConfigurationError(f"{key} must be a boolean")

    for key in ("DISABLE_CSRF", "CSRF_BYPASS", "AUTH_BYPASS",
                "DISABLE_AUTH", "SKIP_AUTHENTICATION",
                "DISABLE_AUTH_VALIDATION", "SKIP_AUTH_VALIDATION"):
        raw = env.get(key)
        if raw is not None and raw.strip().lower() not in _TRUE_VALUES | _FALSE_VALUES:
            raise ProductionConfigurationError(f"{key} must be a boolean")
        if raw is not None and raw.strip().lower() in _TRUE_VALUES:
            raise ProductionConfigurationError(
                f"{key}=true is forbidden in production"
            )

    for key in _AUTH_SECRET_KEYS:
        raw = env.get(key)
        if raw is None or not raw.strip():
            continue
        value = raw.strip()
        if value.casefold() in _INSECURE_SECRET_VALUES or len(value) < 32:
            raise ProductionConfigurationError(
                f"{key} must be a non-default secret of at least 32 characters"
            )


def load_production_settings(
    environ: Mapping[str, str] | None = None,
) -> ProductionSettings:
    """Load settings and fail fast instead of serving a partially wired API."""
    env = os.environ if environ is None else environ
    validate_production_security_config(env)
    postgres_dsn = resolve_postgres_dsn(env)

    redis_url = env.get("REDIS_URL", "").strip()
    if not redis_url:
        host = env.get("REDIS_HOST", "").strip()
        if not host:
            raise ProductionConfigurationError(
                "missing required configuration: REDIS_URL or REDIS_HOST"
            )
        password = _secret(
            env, value_key="REDIS_PASSWORD", file_key="REDIS_PASSWORD_FILE"
        )
        port = env.get("REDIS_PORT", "6379").strip()
        database = env.get("REDIS_DB", "0").strip()
        if not port.isdigit() or not 1 <= int(port) <= 65535:
            raise ProductionConfigurationError("REDIS_PORT must be between 1 and 65535")
        if not database.isdigit():
            raise ProductionConfigurationError("REDIS_DB must be a non-negative integer")
        redis_url = (
            f"redis://:{quote(password, safe='')}@{host}:{port}/{database}"
        )

    origins_value = env.get("ALLOWED_ORIGINS", "").strip()
    origins = tuple(item.strip() for item in origins_value.split(",") if item.strip())
    if not origins:
        raise ProductionConfigurationError(
            "ALLOWED_ORIGINS is required; production must configure exact HTTPS origins"
        )
    origins = validate_allowed_origins(origins)
    return ProductionSettings(
        postgres_dsn=postgres_dsn,
        redis_url=redis_url,
        allowed_origins=origins,
    )
