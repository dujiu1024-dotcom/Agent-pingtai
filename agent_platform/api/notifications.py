"""Read-only notification feed derived from pending approvals and dead letters."""
from __future__ import annotations

from typing import Any, Mapping

from fastapi import APIRouter, HTTPException, Request

from agent_platform.identity.models import Principal


def _principal(request: Request) -> Principal:
    principal = getattr(request.state, "identity.principal", None)
    if principal is None:
        principal = getattr(getattr(request.state, "identity", None), "principal", None)
    if not isinstance(principal, Principal):
        raise HTTPException(401, "authenticated user required")
    return principal


def create_notifications_router(*, connection_factory: Any) -> APIRouter:
    router = APIRouter(prefix="/api/platform/v1/notifications", tags=["notifications"])

    @router.get("")
    async def list_notifications(request: Request, limit: int = 50) -> dict[str, Any]:
        principal = _principal(request)
        limit = max(1, min(limit, 200))
        connection = await connection_factory()
        try:
            async with connection:
                cursor = await connection.execute(
                    """SELECT approval_id, run_id, action, resource, risk_level, created_at
                       FROM platform_approvals
                       WHERE tenant_id=%s AND status='pending'
                       ORDER BY created_at DESC LIMIT %s""",
                    (principal.tenant_id, limit),
                )
                approvals = [dict(row) for row in await cursor.fetchall()]
                cursor = await connection.execute(
                    """SELECT run_id, reason, created_at
                       FROM platform_run_dead_letters
                       WHERE tenant_id=%s AND resolved_at IS NULL
                       ORDER BY created_at DESC LIMIT %s""",
                    (principal.tenant_id, limit),
                )
                dead_letters = [dict(row) for row in await cursor.fetchall()]
                cursor = await connection.execute(
                    """SELECT event.event_id, event.task_id, event.event_type,
                              event.payload, event.occurred_at, run.agent_id,
                              run.last_error, run.started_at, run.finished_at, run.usage
                       FROM platform_task_events AS event
                       JOIN platform_runs AS run
                         ON run.tenant_id=event.tenant_id AND run.run_id=event.run_id
                       WHERE event.tenant_id=%s
                       ORDER BY event.occurred_at DESC LIMIT %s""",
                    (principal.tenant_id, limit),
                )
                task_events = [dict(row) for row in await cursor.fetchall()]
        finally:
            try:
                await connection.close()
            except Exception:
                pass

        items: list[dict[str, Any]] = []
        for row in approvals:
            items.append({
                "id": str(row["approval_id"]),
                "kind": "approval",
                "level": "warning" if int(row["risk_level"]) >= 3 else "info",
                "title": f"待审批：{row['action']}",
                "detail": f"资源 {row['resource']} · 风险 {row['risk_level']}",
                "at": _iso(row.get("created_at")),
                "path": f"/operations/approvals/{row['approval_id']}",
            })
        for row in dead_letters:
            items.append({
                "id": str(row["run_id"]),
                "kind": "dead_letter",
                "level": "error",
                "title": "Run 进入死信",
                "detail": str(row.get("reason") or ""),
                "at": _iso(row.get("created_at")),
                "path": f"/operations/runs/{row['run_id']}",
            })
        items.extend(_task_event_items(task_events))
        items.sort(key=lambda item: str(item.get("at") or ""), reverse=True)
        return {"items": items[:limit], "count": len(items[:limit])}

    return router


def _task_event_items(rows: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in rows:
        failed = row["event_type"] == "task.failed"
        details = [str(row.get("agent_id") or "未分配 Agent")]
        duration = _duration_ms(row.get("started_at"), row.get("finished_at"))
        if duration is not None:
            details.append(f"耗时 {_format_duration(duration)}")
        cost = _usage_cost(row.get("usage"))
        if cost is not None:
            details.append(f"成本 ${cost:.4f}")
        if failed and row.get("last_error"):
            details.append(str(row["last_error"])[:160])
        items.append({
            "id": str(row["event_id"]),
            "kind": "task_failed" if failed else "task_completed",
            "level": "error" if failed else "info",
            "title": "任务失败" if failed else "任务完成",
            "detail": " · ".join(details),
            "at": _iso(row.get("occurred_at")),
            "path": f"/operations/tasks/{row['task_id']}",
        })
    return items


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _duration_ms(started: Any, finished: Any) -> int | None:
    if started is None or finished is None:
        return None
    try:
        return max(0, int((finished - started).total_seconds() * 1000))
    except Exception:
        return None


def _format_duration(value: int) -> str:
    if value < 1000:
        return f"{value}ms"
    seconds = value / 1000
    if seconds < 60:
        return f"{seconds:.1f}s"
    return f"{int(seconds // 60)}m{int(seconds % 60)}s"


def _usage_cost(usage: Any) -> float | None:
    if not isinstance(usage, dict):
        return None
    for key in ("cost_usd", "estimated_cost_usd", "total_cost_usd"):
        try:
            value = float(usage[key])
        except (KeyError, TypeError, ValueError):
            continue
        if value >= 0:
            return value
    return None
