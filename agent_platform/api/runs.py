"""Authenticated tenant-scoped Run status and cancellation API."""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from fastapi import APIRouter, HTTPException, Request

from agent_platform.identity.models import Principal
from agent_platform.runtime.lifecycle import RunLifecycleManager
from agent_platform.streaming.sse import sse_response
from agent_platform.tools.idempotency import EffectConflict

PrincipalResolver = Callable[[Request], Awaitable[Principal]]
LifecycleResolver = Callable[[Principal], Awaitable[RunLifecycleManager]]
InterventionResolver = Callable[[Principal], Awaitable[Any]]
DetailResolver = Callable[[Principal], Awaitable[Any]]
ExecutorResolver = Callable[[Principal], Awaitable[Any]]
PauseResolver = Callable[[Principal, str], Awaitable[Any]]
ToolEffectResolver = Callable[[Principal], Awaitable[Any]]
EventBrokerResolver = Callable[[str], Awaitable[Any]]
BudgetLedgerResolver = Callable[[Principal], Awaitable[Any]]
Authorizer = Callable[[Principal, str, str, str], Awaitable[bool]]

_TITLE_KEYS = ("prompt", "task", "title", "query", "message", "instruction", "content", "summary")


def _run_title(raw: Any) -> str:
    """从 run.input 提取一句可读标题，供运行列表展示。"""
    text = ""
    if isinstance(raw, str):
        text = raw.strip()
    elif isinstance(raw, dict):
        for key in _TITLE_KEYS:
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                text = value.strip()
                break
    if not text:
        return ""
    return text[:80] + ("…" if len(text) > 80 else "")


def create_runs_router(
    *, resolve_principal: PrincipalResolver,
    resolve_lifecycle: LifecycleResolver,
    authorize: Authorizer,
    resolve_interventions: InterventionResolver | None = None,
    resolve_details: DetailResolver | None = None,
    resolve_executor: ExecutorResolver | None = None,
    resolve_pause: PauseResolver | None = None,
    resolve_tool_effects: ToolEffectResolver | None = None,
    resolve_event_broker: EventBrokerResolver | None = None,
    resolve_budget_ledger: BudgetLedgerResolver | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/platform/v1/runs", tags=["runs"])

    async def context(request: Request, run_id: str, action: str):
        principal = await resolve_principal(request)
        if not await authorize(principal, "run", run_id, action):
            raise HTTPException(403, "Run access denied")
        lifecycle = await resolve_lifecycle(principal)
        return principal, lifecycle

    @router.get("")
    @router.get("/")
    async def list_runs(request: Request, limit: int = 20):
        principal = await resolve_principal(request)
        lifecycle = await resolve_lifecycle(principal)
        snapshots = await lifecycle.list_recent(principal.tenant_id, limit=max(1, min(limit, 200)))
        return {
            "items": [
                {
                    "run_id": s.run_id,
                    "tenant_id": s.tenant_id,
                    "status": s.status.value,
                    "version": s.version,
                    "checkpoint_ref": s.checkpoint_ref,
                    "last_error": s.last_error,
                    "title": _run_title(s.input),
                    "updated_at": s.updated_at.isoformat() if s.updated_at else None,
                }
                for s in snapshots
            ]
        }

    def serialize(run: Any) -> dict[str, Any]:
        started = getattr(run, "started_at", None)
        finished = getattr(run, "finished_at", None)
        duration_ms: int | None = None
        if started and finished:
            try:
                duration_ms = int((finished - started).total_seconds() * 1000)
            except Exception:
                duration_ms = None
        return {
            "run_id": run.run_id,
            "task_id": getattr(run, "task_id", None),
            "agent_id": getattr(run, "agent_id", None),
            "trace_id": getattr(run, "trace_id", None),
            "status": run.status.value,
            "version": run.version,
            "checkpoint_ref": run.checkpoint_ref,
            "last_error": run.last_error,
            "duration_ms": duration_ms,
            "output": getattr(run, "output", None),
            "input": getattr(run, "input", None),
            "usage": getattr(run, "usage", None),
            "created_at": (run.created_at.isoformat() if run.created_at else None) if hasattr(run, "created_at") else None,
            "started_at": (run.started_at.isoformat() if run.started_at else None) if hasattr(run, "started_at") else None,
            "finished_at": (run.finished_at.isoformat() if run.finished_at else None) if hasattr(run, "finished_at") else None,
            "updated_at": run.updated_at.isoformat() if run.updated_at else None,
        }

    def _extract_output_text(raw: Any) -> str | None:
        """从 run.output 里提取可直接渲染的纯文本。

        三种形态都处理：
          - None → None
          - dict 含 "output" str → 取 inner
          - dict 无 "output" 但本身就是 model response → 取 result / content
          - str → 原样返回
          - 其它 → None（避免前端渲染垃圾）
        """
        if raw is None:
            return None
        if isinstance(raw, str):
            text = raw.strip()
            return text or None
        if isinstance(raw, dict):
            for key in ("output", "content", "result", "text", "message"):
                value = raw.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
            return None
        return None

    @router.get("/{run_id}")
    async def get_run(run_id: str, request: Request):
        principal, lifecycle = await context(request, run_id, "read")
        run = await lifecycle.store.get(principal.tenant_id, run_id)
        if run is None:
            raise HTTPException(404, "Run not found")
        if resolve_details is not None:
            details = await resolve_details(principal)
            detail = await details.get(tenant_id=principal.tenant_id, run_id=run_id)
            if detail is None:
                raise HTTPException(404, "Run not found")
            result = dict(detail)
        else:
            result = serialize(run)
        if resolve_budget_ledger is not None:
            ledger = await resolve_budget_ledger(principal)
            try:
                snapshot = await ledger.snapshot(principal.tenant_id, run_id)
                result["budget"] = {
                    "max_tokens": snapshot.max_tokens,
                    "max_cost_usd": str(snapshot.max_cost_usd),
                    "reserved_tokens": snapshot.reserved_tokens,
                    "reserved_cost_usd": str(snapshot.reserved_cost_usd),
                    "actual_tokens": snapshot.actual_tokens,
                    "actual_cost_usd": str(snapshot.actual_cost_usd),
                    "remaining_tokens": snapshot.remaining_tokens,
                    "remaining_cost_usd": str(snapshot.remaining_cost_usd),
                    "overrun_reason": snapshot.overrun_reason,
                }
            except KeyError:
                result["budget"] = None
            result["model_call_usage"] = await ledger.list_model_calls(
                tenant_id=principal.tenant_id, run_id=run_id, limit=200,
            )
        # 派生 output_text：output 字段若为 {"output": "...markdown...", "usage": {...}}
        # 或直接为字符串，提取出可直接渲染的纯文本。不动原 output 字段，加新字段。
        raw_output = result.get("output")
        result["output_text"] = _extract_output_text(raw_output)
        return result

    @router.post("/{run_id}/cancel")
    async def cancel_run(run_id: str, request: Request):
        principal, lifecycle = await context(request, run_id, "cancel")
        try:
            run = await lifecycle.cancel(principal.tenant_id, run_id)
        except KeyError as exc:
            raise HTTPException(404, "Run not found") from exc
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
        if resolve_interventions is not None:
            service = await resolve_interventions(principal)
            record_action = getattr(service, "record_action", None)
            if callable(record_action):
                try:
                    await record_action(
                        tenant_id=principal.tenant_id, run_id=run_id,
                        actor_id=principal.user_id, event_type="human.run_cancel_requested",
                        payload={"status": run.status.value, "version": run.version},
                    )
                except KeyError as exc:
                    raise HTTPException(404, "Run not found") from exc
                except (PermissionError, ValueError) as exc:
                    raise HTTPException(409, str(exc)) from exc
        return serialize(run)



    if resolve_pause is not None or resolve_executor is not None:
        @router.post("/{run_id}/pause")
        async def pause_run(run_id: str, request: Request):
            principal, _ = await context(request, run_id, "pause")
            # 生产装配用 resolve_pause(principal, run_id)：executor 解析器需要
            # (task record, worker_id) 两个参数才能重建该 Run 的执行体，只传
            # principal 会在调用期崩成 500。
            async def pause(target: Any) -> Any:
                return await target.pause(
                    tenant_id=principal.tenant_id, run_id=run_id,
                    reason="paused by authorized human operator",
                )

            try:
                executor = (
                    await resolve_pause(principal, run_id)
                    if resolve_pause is not None
                    else await resolve_executor(principal)
                )
                if callable(getattr(executor, "__aenter__", None)) and callable(
                    getattr(executor, "__aexit__", None)
                ):
                    async with executor as scoped:
                        run = await pause(scoped)
                else:
                    run = await pause(executor)
            except KeyError as exc:
                raise HTTPException(404, "Run not found") from exc
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            if resolve_interventions is not None:
                service = await resolve_interventions(principal)
                record_action = getattr(service, "record_action", None)
                if callable(record_action):
                    try:
                        await record_action(
                            tenant_id=principal.tenant_id, run_id=run_id,
                            actor_id=principal.user_id, event_type="human.run_paused",
                            payload={"status": run.status.value, "version": run.version},
                        )
                    except KeyError as exc:
                        raise HTTPException(404, "Run not found") from exc
                    except (PermissionError, ValueError) as exc:
                        raise HTTPException(409, str(exc)) from exc
            return serialize(run)

    @router.get("/{run_id}/budget-usage")
    async def run_budget_usage(run_id: str, request: Request):
        principal, lifecycle = await context(request, run_id, "read")
        if resolve_budget_ledger is None:
            raise HTTPException(404, "budget ledger not configured")
        ledger = await resolve_budget_ledger(principal)
        # Support both snapshot+list_model_calls interface and a consolidated
        # get_run_budget_report (used by lightweight test doubles).
        get_report = getattr(ledger, "get_run_budget_report", None)
        if get_report is not None:
            report = await get_report(principal.tenant_id, run_id)
            if report is None:
                raise HTTPException(404, "Run budget not found")
            return report
        try:
            snapshot = await ledger.snapshot(principal.tenant_id, run_id)
        except KeyError:
            raise HTTPException(404, "Run budget not found")
        budget = {
            "max_tokens": snapshot.max_tokens,
            "max_cost_usd": str(snapshot.max_cost_usd),
            "reserved_tokens": snapshot.reserved_tokens,
            "reserved_cost_usd": str(snapshot.reserved_cost_usd),
            "actual_tokens": snapshot.actual_tokens,
            "actual_cost_usd": str(snapshot.actual_cost_usd),
            "remaining_tokens": snapshot.remaining_tokens,
            "remaining_cost_usd": str(snapshot.remaining_cost_usd),
            "overrun_reason": snapshot.overrun_reason,
        }
        calls = await ledger.list_model_calls(
            tenant_id=principal.tenant_id, run_id=run_id, limit=200,
        )
        return {"budget": budget, "calls": calls}

    @router.post("/{run_id}/resume")
    async def resume_run(run_id: str, request: Request):
        principal, lifecycle = await context(request, run_id, "resume")
        service = await resolve_interventions(principal) if resolve_interventions is not None else None
        try:
            ensure_resolved = getattr(service, "ensure_decisions_resolved", None)
            if callable(ensure_resolved):
                await ensure_resolved(tenant_id=principal.tenant_id, run_id=run_id)
            run = await lifecycle.request_resume(principal.tenant_id, run_id)
        except KeyError as exc:
            raise HTTPException(404, "Run not found") from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if service is not None:
            record_action = getattr(service, "record_action", None)
            if callable(record_action):
                await record_action(
                    tenant_id=principal.tenant_id, run_id=run_id,
                    actor_id=principal.user_id, event_type="human.run_resumed",
                    payload={"status": run.status.value},
                )
        return serialize(run)

    if resolve_interventions is not None:
        @router.post("/{run_id}/interventions", status_code=201)
        async def submit_intervention(run_id: str, request: Request):
            principal, lifecycle = await context(request, run_id, "intervene")
            if await lifecycle.store.get(principal.tenant_id, run_id) is None:
                raise HTTPException(404, "Run not found")
            try:
                body = await request.json()
            except Exception as exc:
                raise HTTPException(400, "JSON object is required") from exc
            if not isinstance(body, dict) or not isinstance(body.get("payload"), dict):
                raise HTTPException(400, "kind and payload object are required")
            service = await resolve_interventions(principal)
            try:
                result = await service.submit(
                    tenant_id=principal.tenant_id, run_id=run_id,
                    actor_id=principal.user_id, kind=str(body.get("kind") or ""),
                    payload=body["payload"],
                )
            except KeyError as exc:
                raise HTTPException(404, "Run not found") from exc
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            return dict(result)

        @router.post("/{run_id}/interventions/{intervention_id}/decision")
        async def decide_intervention(run_id: str, intervention_id: str, request: Request):
            principal, lifecycle = await context(request, run_id, "intervene")
            if await lifecycle.store.get(principal.tenant_id, run_id) is None:
                raise HTTPException(404, "Run not found")
            try:
                body = await request.json()
            except Exception as exc:
                raise HTTPException(400, "JSON object is required") from exc
            if (
                not isinstance(body, dict)
                or not isinstance(body.get("decision"), str)
                or not isinstance(body.get("rationale", ""), str)
            ):
                raise HTTPException(400, "decision and optional rationale are required")
            service = await resolve_interventions(principal)
            try:
                result = await service.decide(
                    tenant_id=principal.tenant_id, run_id=run_id,
                    intervention_id=intervention_id, actor_id=principal.user_id,
                    decision=body["decision"], rationale=body.get("rationale", ""),
                )
            except KeyError as exc:
                raise HTTPException(404, "intervention not found") from exc
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            return dict(result)

        @router.post("/{run_id}/result/revisions")
        async def revise_run_result(run_id: str, request: Request):
            principal, lifecycle = await context(request, run_id, "intervene")
            if await lifecycle.store.get(principal.tenant_id, run_id) is None:
                raise HTTPException(404, "Run not found")
            try:
                body = await request.json()
            except Exception as exc:
                raise HTTPException(400, "JSON object is required") from exc
            if (
                not isinstance(body, dict)
                or not isinstance(body.get("output"), dict)
                or not isinstance(body.get("reason"), str)
            ):
                raise HTTPException(400, "output object and revision reason are required")
            service = await resolve_interventions(principal)
            try:
                result = await service.revise_result(
                    tenant_id=principal.tenant_id, run_id=run_id,
                    actor_id=principal.user_id, output=body["output"],
                    reason=body["reason"],
                )
            except KeyError as exc:
                raise HTTPException(404, "Run not found") from exc
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            return dict(result)

        @router.get("/{run_id}/interventions")
        async def list_interventions(run_id: str, request: Request):
            principal, lifecycle = await context(request, run_id, "read")
            if await lifecycle.store.get(principal.tenant_id, run_id) is None:
                raise HTTPException(404, "Run not found")
            service = await resolve_interventions(principal)
            return {"items": await service.list_interventions(
                tenant_id=principal.tenant_id, run_id=run_id,
            )}

        @router.get("/{run_id}/events")
        async def list_run_events(run_id: str, request: Request, limit: int = 200):
            principal, lifecycle = await context(request, run_id, "read")
            if await lifecycle.store.get(principal.tenant_id, run_id) is None:
                raise HTTPException(404, "Run not found")
            service = await resolve_interventions(principal)
            try:
                items = await service.list_events(
                    tenant_id=principal.tenant_id, run_id=run_id, limit=limit,
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            return {"items": items}



    if resolve_event_broker is not None:
        @router.get("/{run_id}/stream")
        async def stream_run_events(run_id: str, request: Request):
            principal, lifecycle = await context(request, run_id, "read")
            if await lifecycle.store.get(principal.tenant_id, run_id) is None:
                raise HTTPException(404, "Run not found")
            broker = await resolve_event_broker(principal.tenant_id)
            try:
                events = await broker.subscribe(
                    tenant_id=principal.tenant_id, run_id=run_id,
                    last_event_id=request.headers.get("last-event-id"),
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            except RuntimeError as exc:
                raise HTTPException(503, str(exc)) from exc
            return sse_response(events)

    if resolve_tool_effects is not None:
        def serialize_effect(effect: Any) -> dict[str, Any]:
            return {
                "run_id": effect.run_id,
                "call_id": effect.call_id,
                "action_digest": effect.action_digest,
                "actor_id": effect.actor_id,
                "state": effect.state,
                "result": effect.result,
                "error": effect.error,
                "created_at": effect.created_at.isoformat() if effect.created_at else None,
                "updated_at": effect.updated_at.isoformat() if effect.updated_at else None,
                "resolution": effect.resolution,
                "reconciled_by": effect.reconciled_by,
                "reconciliation_note": effect.reconciliation_note,
                "reconciled_at": effect.reconciled_at.isoformat() if effect.reconciled_at else None,
            }

        @router.get("/{run_id}/tool-effects/{call_id}")
        async def get_tool_effect(run_id: str, call_id: str, request: Request):
            principal, lifecycle = await context(request, run_id, "read")
            if await lifecycle.store.get(principal.tenant_id, run_id) is None:
                raise HTTPException(404, "Run not found")
            service = await resolve_tool_effects(principal)
            effect = await service.store.get(
                tenant_id=principal.tenant_id, run_id=run_id, call_id=call_id,
            )
            if effect is None:
                raise HTTPException(404, "tool effect not found")
            return serialize_effect(effect)

        @router.post("/{run_id}/tool-effects/{call_id}/reconcile")
        async def reconcile_tool_effect(run_id: str, call_id: str, request: Request):
            principal, lifecycle = await context(request, run_id, "reconcile")
            if await lifecycle.store.get(principal.tenant_id, run_id) is None:
                raise HTTPException(404, "Run not found")
            try:
                body = await request.json()
            except Exception as exc:
                raise HTTPException(400, "JSON object is required") from exc
            if (
                not isinstance(body, dict)
                or not isinstance(body.get("resolution"), str)
                or not isinstance(body.get("note"), str)
            ):
                raise HTTPException(400, "resolution and note are required")
            service = await resolve_tool_effects(principal)
            try:
                effect = await service.reconcile(
                    tenant_id=principal.tenant_id, run_id=run_id, call_id=call_id,
                    operator_id=principal.user_id, resolution=body["resolution"],
                    note=body["note"], result=body.get("result"),
                )
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc
            except KeyError as exc:
                raise HTTPException(404, "tool effect not found") from exc
            except (ValueError, EffectConflict) as exc:
                raise HTTPException(409, str(exc)) from exc
            return serialize_effect(effect)

    return router
