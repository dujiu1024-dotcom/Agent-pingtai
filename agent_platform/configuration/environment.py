"""Single source of truth for local env files, the PostgreSQL DSN chain and origins.

The ASGI/worker entrypoints, the Feishu adapter and several operator scripts used
to carry their own copies of these rules, so ``deploy/.env.example`` and the code
reading it could drift apart (for example ``POSTGRES_HOST`` or ``REDIS_HOST``
missing while ``production_config`` already required them). Parsing, priority and
validation live here only.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Mapping, MutableMapping
from urllib.parse import quote, urlsplit

# 优先级与 ``start.sh`` / ``stop.sh`` 使用的仓库根 ``.env`` 一致：
# 先读专用环境文件，再回落到通用 ``.env``；进程环境变量始终优先。
ENV_FILE_PRIORITY = (".env.prod", ".env.dev", ".env")
POSTGRES_DSN_KEYS = ("AGENT_PLATFORM_DSN", "DATABASE_URL", "FDE_DATABASE_URL")
LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})


def repo_root() -> Path:
    # agent_platform/configuration/environment.py → 仓库根目录
    return Path(__file__).resolve().parents[2]


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse ``KEY=VALUE`` lines; comments, blanks and empty values are ignored."""
    values: dict[str, str] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if key and value:
            values[key] = value
    return values


def load_env_files(
    *, environ: MutableMapping[str, str] | None = None, root: Path | None = None,
) -> tuple[str, ...]:
    """Load ``.env.prod`` → ``.env.dev`` → ``.env`` into ``environ``.

    Existing process environment values are never overwritten (the shell wins),
    matching the previous Feishu adapter behaviour. Returns the files that
    contributed at least one value, in priority order.
    """
    target = os.environ if environ is None else environ
    base = repo_root() if root is None else Path(root)
    loaded: list[str] = []
    for name in ENV_FILE_PRIORITY:
        values = parse_env_file(base / name)
        if not values:
            continue
        for key, value in values.items():
            if str(target.get(key, "")).strip():
                continue
            target[key] = value
        loaded.append(name)
    return tuple(loaded)


def resolve_env_value(
    key: str, *, environ: Mapping[str, str] | None = None, root: Path | None = None,
) -> tuple[str, str]:
    """Return ``(value, source)``: process environment first, then the .env chain."""
    env = os.environ if environ is None else environ
    direct = str(env.get(key, "")).strip()
    if direct:
        return direct, "environment"
    base = repo_root() if root is None else Path(root)
    for name in ENV_FILE_PRIORITY:
        value = str(parse_env_file(base / name).get(key, "")).strip()
        if value:
            return value, name
    return "", ""


def explicit_postgres_dsn(environ: Mapping[str, str] | None = None) -> str:
    """Return the first configured DSN, following :data:`POSTGRES_DSN_KEYS`."""
    env = os.environ if environ is None else environ
    for key in POSTGRES_DSN_KEYS:
        value = str(env.get(key, "")).strip()
        if value:
            return value
    return ""


def read_secret(
    environ: Mapping[str, str], *, value_key: str, file_key: str,
) -> str:
    """Read a secret from ``value_key`` or ``file_key`` (never both)."""
    direct = str(environ.get(value_key, "")).strip()
    secret_file = str(environ.get(file_key, "")).strip()
    if direct and secret_file:
        raise ValueError(f"configure only one of {value_key} or {file_key}")
    if secret_file:
        try:
            direct = Path(secret_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ValueError(
                f"cannot read required secret file configured by {file_key}"
            ) from exc
    if not direct:
        raise ValueError(
            f"missing required configuration: {value_key} or {file_key}"
        )
    return direct


def _port(environ: Mapping[str, str], key: str, default: str) -> int:
    raw = str(environ.get(key, default)).strip()
    if not raw.isdigit() or not 1 <= int(raw) <= 65535:
        raise ValueError(f"{key} must be between 1 and 65535")
    return int(raw)


def postgres_dsn(environ: Mapping[str, str] | None = None) -> str:
    """Resolve the PostgreSQL DSN through one documented priority chain.

    ``AGENT_PLATFORM_DSN`` → ``DATABASE_URL`` → ``FDE_DATABASE_URL`` →
    ``POSTGRES_HOST`` / ``POSTGRES_DB`` / ``POSTGRES_USER`` combined with
    ``POSTGRES_PASSWORD`` (or ``POSTGRES_PASSWORD_FILE``) and ``POSTGRES_PORT``.

    Returns an empty string when nothing is configured, so callers can raise a
    context-appropriate error; malformed components raise :class:`ValueError`.
    """
    env = os.environ if environ is None else environ
    explicit = explicit_postgres_dsn(env)
    if explicit:
        return explicit
    host = str(env.get("POSTGRES_HOST", "")).strip()
    database = str(env.get("POSTGRES_DB", "")).strip()
    username = str(env.get("POSTGRES_USER", "")).strip()
    if not all((host, database, username)):
        return ""
    password = read_secret(
        env, value_key="POSTGRES_PASSWORD", file_key="POSTGRES_PASSWORD_FILE",
    )
    port = _port(env, "POSTGRES_PORT", "5432")
    return (
        f"postgresql://{quote(username, safe='')}:{quote(password, safe='')}"
        f"@{host}:{port}/{quote(database, safe='')}"
    )


def redis_url(environ: Mapping[str, str] | None = None) -> str:
    """Resolve Redis through ``REDIS_URL`` → ``REDIS_HOST`` components.

    Returns an empty string when nothing is configured.
    """
    env = os.environ if environ is None else environ
    explicit = str(env.get("REDIS_URL", "")).strip()
    if explicit:
        return explicit
    host = str(env.get("REDIS_HOST", "")).strip()
    if not host:
        return ""
    password = read_secret(
        env, value_key="REDIS_PASSWORD", file_key="REDIS_PASSWORD_FILE",
    )
    port = _port(env, "REDIS_PORT", "6379")
    database = str(env.get("REDIS_DB", "0")).strip() or "0"
    if not database.isdigit():
        raise ValueError("REDIS_DB must be a non-negative integer")
    return f"redis://:{quote(password, safe='')}@{host}:{port}/{database}"


def exact_origin(value: str) -> str:
    """Validate an exact origin literal and return its normalized form."""
    parsed = urlsplit(str(value).strip())
    if not parsed.netloc or parsed.path or parsed.query or parsed.fragment:
        raise ValueError("origins must be exact HTTPS origins without path, query or fragment")
    if parsed.username is not None or parsed.password is not None or "*" in parsed.netloc:
        raise ValueError("origins must be exact HTTPS origins without credentials or wildcards")
    scheme = (parsed.scheme or "https").lower()
    return f"{scheme}://{parsed.netloc.lower()}"


def require_https_origin(value: str, *, allow_localhost_http: bool = False) -> str:
    """Enforce the HTTPS origin rule, optionally tolerating loopback HTTP."""
    normalized = exact_origin(value)
    parsed = urlsplit(normalized)
    if parsed.scheme == "https":
        return normalized
    if allow_localhost_http and parsed.scheme == "http" and parsed.hostname in LOCAL_HOSTNAMES:
        return normalized
    raise ValueError(
        "origins must be exact HTTPS origins (loopback HTTP is allowed only locally)"
    )


def parse_allowed_origins(
    values: str | Iterable[str], *, allow_localhost_http: bool = False,
) -> tuple[str, ...]:
    """Parse a comma-separated (or iterable) origin allowlist."""
    items = values.split(",") if isinstance(values, str) else values
    return tuple(
        require_https_origin(item, allow_localhost_http=allow_localhost_http)
        for item in items if str(item).strip()
    )
