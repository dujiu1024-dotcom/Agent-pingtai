"""Strict environment parsing shared by the production API and worker entrypoints."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

from agent_platform.configuration.environment import (
    parse_allowed_origins,
    postgres_dsn,
    redis_url,
)


class ProductionConfigurationError(ValueError):
    """Raised when a production process cannot be safely configured."""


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
    # DSN / Redis 解析统一走 configuration.environment 的单优先级链，
    # 避免本文件与 registry_tools / bootstrap / scripts 各有一套顺序。
    try:
        resolved_dsn = postgres_dsn(env)
    except ValueError as exc:
        raise ProductionConfigurationError(str(exc)) from exc
    if not resolved_dsn:
        raise ProductionConfigurationError(
            "missing required configuration: AGENT_PLATFORM_DSN, DATABASE_URL, "
            "FDE_DATABASE_URL, or POSTGRES_HOST/POSTGRES_DB/POSTGRES_USER"
        )
    postgres_dsn_value = resolved_dsn

    try:
        resolved_redis = redis_url(env)
    except ValueError as exc:
        raise ProductionConfigurationError(str(exc)) from exc
    if not resolved_redis:
        raise ProductionConfigurationError(
            "missing required configuration: REDIS_URL or REDIS_HOST"
        )
    redis_url_value = resolved_redis

    origins_value = env.get("ALLOWED_ORIGINS", "").strip()
    if not origins_value:
        raise ProductionConfigurationError(
            "ALLOWED_ORIGINS is required; production must configure exact HTTPS origins"
        )
    try:
        # 本地/回环 HTTP origin 仍允许（与既有行为一致），真实域名必须是精确 HTTPS。
        origins = parse_allowed_origins(origins_value, allow_localhost_http=True)
    except ValueError as exc:
        raise ProductionConfigurationError(str(exc)) from exc
    if not origins:
        raise ProductionConfigurationError(
            "ALLOWED_ORIGINS is required; production must configure exact HTTPS origins"
        )
    return ProductionSettings(
        postgres_dsn=postgres_dsn_value,
        redis_url=redis_url_value,
        allowed_origins=origins,
    )
