"""HTTP API for human approval requests and decisions."""
from __future__ import annotations

import inspect
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request

from agent_platform.approval.lifecycle_resume import resume_run_after_approval
from agent_platform.approval.policy import RiskLevel
from agent_platform.approval.service import ApprovalService
from agent_platform.identity.models import Principal


def create_approval_router(*, service: ApprovalService,
                           authorize_approver: Callable[[Principal, str, str], Any],
                           resolve_risk_level: Callable[[Principal, str, str], Any],
                           resolve_lifecycle: Callable[[Principal], Any] | None = None) -> APIRouter:
    router = APIRouter(prefix="/api/platform/v1/approvals", tags=["approvals"])

    def principal(request: Request) -> Principal:
        value = getattr(request.state, "identity.principal", None)
        if not isinstance(value, Principal):
            raise HTTPException(401, "authenticated user required")
        return value

    async def can_approve(actor: Principal, action: str, resource: str) -> bool:
        result = authorize_approver(actor, action, resource)
        if inspect.isawaitable(result):
            result = await result
        return result is True

    @router.post("", status_code=201)
    async def request_approval(request: Request):
        actor = principal(request)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("JSON object required")
            parameters = body.get("parameters", {})
            if not isinstance(parameters, dict):
                raise ValueError("parameters must be an object")
            action = str(body.get("action") or "")
            resource = str(body.get("resource") or "")
            risk_level = resolve_risk_level(actor, action, resource)
            if inspect.isawaitable(risk_level):
                risk_level = await risk_level
            if not isinstance(risk_level, RiskLevel):
                raise ValueError("trusted approval policy returned an invalid risk level")
            record = await service.request(
                tenant_id=actor.tenant_id, actor_id=actor.user_id,
                action=action, resource=resource, parameters=parameters,
                risk_level=risk_level,
                run_id=str(body["run_id"]) if body.get("run_id") else None,
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"approval_id": record.approval_id, "status": record.status,
                "action_hash": record.action_hash, "policy_version": record.policy_version, "expires_at": record.expires_at.isoformat()}

    @router.get("")
    async def pending_approvals(request: Request, limit: int = 100):
        actor = principal(request)
        try:
            records = await service.pending(tenant_id=actor.tenant_id, limit=limit)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        visible = []
        for x in records:
            if await can_approve(actor, x.action, x.resource):
                visible.append({
                    "approval_id": x.approval_id, "run_id": x.run_id,
                    "task_id": x.task_id,
                    "action": x.action, "resource": x.resource,
                    "risk_level": x.risk_level, "requested_by": x.requested_by,
                    "status": x.status, "expires_at": x.expires_at.isoformat(),
                })
        return {"items": visible}

    @router.get("/{approval_id}")
    async def get_approval(approval_id: str, request: Request):
        actor = principal(request)
        try:
            record = await service.get(tenant_id=actor.tenant_id, approval_id=approval_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if record is None:
            raise HTTPException(404, "approval not found")
        if record.requested_by != actor.user_id and not await can_approve(actor, record.action, record.resource):
            raise HTTPException(404, "approval not found")
        return {
            "approval_id": record.approval_id, "run_id": record.run_id,
            # 归属主体是 Run；task_id 由 run 推导，存量行回落列值。
            "task_id": record.task_id,
            "action": record.action, "resource": record.resource,
            "risk_level": record.risk_level, "action_hash": record.action_hash,
            "requested_by": record.requested_by, "decided_by": record.decided_by,
            "status": record.status, "expires_at": record.expires_at.isoformat(),
        }

    @router.post("/{approval_id}/decision")
    async def decide_approval(approval_id: str, request: Request):
        actor = principal(request)
        record = await service.get(tenant_id=actor.tenant_id, approval_id=approval_id)
        if record is None:
            raise HTTPException(404, "approval not found")
        if not await can_approve(actor, record.action, record.resource):
            raise HTTPException(403, "approval permission required")
        try:
            body = await request.json()
            approved = body.get("approved") if isinstance(body, dict) else None
            if not isinstance(approved, bool):
                raise ValueError("approved must be boolean")
            # 单 owner 自审批必须每次显式确认；缺省、字符串真值一律不算。
            confirm_self_approval = (
                body.get("confirm_self_approval") is True
                if isinstance(body, dict) else False
            )
            changed = await service.decide(
                tenant_id=actor.tenant_id, approval_id=approval_id,
                approver_id=actor.user_id, approved=approved,
                confirm_self_approval=confirm_self_approval,
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not changed:
            raise HTTPException(409, "approval is expired, already decided, or unavailable")
        self_approval = record.requested_by == actor.user_id
        run_resume = "not_requested"
        if approved and record.run_id:
            run_resume = await resume_run_after_approval(
                resolve_lifecycle, actor, record.run_id,
            )
        return {
            "approval_id": approval_id,
            "status": "approved" if approved else "rejected",
            "run_id": record.run_id,
            "self_approval": self_approval,
            "run_resume": run_resume,
        }

    @router.post("/{approval_id}/revoke")
    async def revoke_approval(approval_id: str, request: Request):
        actor = principal(request)
        record = await service.get(tenant_id=actor.tenant_id, approval_id=approval_id)
        if record is None:
            raise HTTPException(404, "approval not found")
        allow_admin = await can_approve(actor, record.action, record.resource)
        try:
            changed = await service.revoke(
                tenant_id=actor.tenant_id, approval_id=approval_id,
                actor_id=actor.user_id, allow_admin=allow_admin,
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not changed:
            raise HTTPException(409, "approval is expired, already decided, or unavailable")
        return {"approval_id": approval_id, "status": "revoked"}

    return router
