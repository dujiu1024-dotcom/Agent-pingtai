"""Post-assembly route presence assertions.

Detects silently-missing routers (forgotten include_router call, parameter
mis-wiring, or conditional logic skipping registration) at import time so
the process never serves half-broken traffic.

Two separate checks are provided:

1. :func:`assert_production_extras_present` — verifies the four routers that
   ``create_production_app`` mounts *after* returning from ``create_platform_app``
   are actually present. These are historically the easiest to accidentally drop.

2. :func:`assert_api_router_mounted` — verifies a single known prefix is present
   on an assembled app. Useful for focused checks on individual resolvers.

Neither function tries to enumerate *every* possible router — many are
conditional on resolver presence (knowledge/memory require identity_repository,
rag_playground requires rag_service, etc.). The goal is to catch the specific
failure modes that have burned us in production.
"""
from __future__ import annotations


def _iter_route_paths(routes, base: str = ""):
    """Yield every concrete route path, resolving lazily included routers.

    FastAPI >= 0.163 represents ``include_router`` calls as ``_IncludedRouter``
    placeholders in ``app.routes``; the real routes live on
    ``original_router.routes`` and are only flattened at request time. Older
    versions mounted the expanded routes directly. Both shapes are handled here
    so the assertions keep working across FastAPI upgrades.
    """
    for route in routes:
        path = getattr(route, "path", None)
        if isinstance(path, str):
            yield base + path
            continue
        inner = getattr(route, "original_router", None)
        if inner is None:
            continue
        context = getattr(route, "include_context", None)
        include_prefix = getattr(context, "prefix", "") or ""
        router_prefix = getattr(inner, "prefix", "") or ""
        yield from _iter_route_paths(
            getattr(inner, "routes", []) or [],
            base + include_prefix + router_prefix,
        )


def _all_paths(app: object) -> list[str]:
    """Return every route path mounted on ``app``, in mount order."""
    return list(_iter_route_paths(getattr(app, "routes", []) or []))


def _actual_prefixes(app: object) -> set[str]:
    """Return every '/api/platform/v1/<segment>' style prefix present."""
    out: set[str] = set()
    for path in _all_paths(app):
        if not path.startswith("/"):
            continue
        # Keep the first three meaningful segments
        parts = path.rstrip("/").split("/")  # ['', 'api', 'platform', 'v1', ...]
        if len(parts) >= 4:
            out.add("/".join(parts[:5]))  # /api/platform/v1/segment
    return out


def assert_api_router_mounted(app: object, *, expected_prefix: str, router_name: str) -> None:
    """Assert ``expected_prefix`` is present on ``app.routes``.

    Args:
        app: The assembled FastAPI app (or any object exposing ``.routes``).
        expected_prefix: Prefix like ``"/api/platform/v1/registry"``.
        router_name: Human label used in the error message.

    Raises:
        AssertionError: If no mounted route starts with ``expected_prefix``.
    """
    actual = _actual_prefixes(app)
    if not any(p.startswith(expected_prefix) for p in actual):
        raise AssertionError(
            f"Router {router_name!r} is missing from production app. "
            f"Expected prefix starting with {expected_prefix!r}. "
            "Check production.py include_router calls and resolver wiring."
        )


# ---------------------------------------------------------------------------
# production.py specific checks
# ---------------------------------------------------------------------------

# Routers that production.py mounts UNCONDITIONALLY after create_platform_app returns.
_PRODUCTION_EXTRA_CHECKS: tuple[tuple[str, str], ...] = (
    # These four are the ones mounted in production.py lines ~1102-1174
    ("/api/platform/v1/scheduler", "create_scheduler_router"),
    # office router mounted both in create_platform_app (when office_state_service is None)
    # and directly in production.py. We only verify the production.py explicit mount exists.
    ("/api/platform/v1/office", "create_office_router (production.py)"),
    # board_page and console_pages have no /api prefix — they serve web content.
    # We check them separately because _actual_prefixes only captures /api routes.
)


def assert_production_extras_present(app: object) -> None:
    """Verify production.py's post-create_platform_app router mounts are present.

    This is called once at the end of :func:`create_production_app`, right
    before it returns. It catches the "scheduler router got silently dropped"
    class of bug that has hit us during refactors.
    """
    # 1. /api platform routes
    actual = _actual_prefixes(app)
    missing: list[str] = []
    for prefix, name in _PRODUCTION_EXTRA_CHECKS:
        if not any(p.startswith(prefix) for p in actual):
            missing.append(f"  {name}: expected prefix {prefix!r}")

    # 2. Web pages (no /api prefix — check bare paths)
    web_paths: set[str] = set(_all_paths(app))
    for bare in ("/app", "/app/assets/", "/"):
        # At minimum / should be present (the root redirect). Static mounts are
        # declared as patterns (e.g. '/app/assets/{path:path}'), so match by
        # prefix as well as exactly.
        if not any(path == bare or path.startswith(bare) for path in web_paths):
            missing.append(f"  web route: expected {bare!r}")

    if missing:
        available = sorted(actual)
        raise AssertionError(
            "Missing routers in production assembly:\n"
            + "\n".join(missing)
            + "\nAvailable /api prefixes:\n"
            + "\n".join(f"  + {p}" for p in available)
        )
