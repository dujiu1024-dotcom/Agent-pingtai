"""Resume a paused Run once its approval is approved.

Kept free of HTTP/FastAPI imports so the trusted executor and tests can call the
same logic. A resume failure must never roll back an already persisted decision;
it is reported back to the caller as a status string instead.
"""
from __future__ import annotations

import inspect
from typing import Any, Callable


async def resume_run_after_approval(
    resolver: Callable[[Any], Any] | None,
    actor: Any,
    run_id: str | None,
) -> str:
    if not run_id or resolver is None:
        return "not_requested"
    try:
        lifecycle = resolver(actor)
        if inspect.isawaitable(lifecycle):
            lifecycle = await lifecycle
        await lifecycle.request_resume(actor.tenant_id, run_id)
        return "requested"
    except KeyError:
        return "run_not_found"
    except ValueError as exc:
        return f"skipped:{exc}"[:160]
    except Exception as exc:  # noqa: BLE001 - decision is already durable
        return f"error:{type(exc).__name__}"
