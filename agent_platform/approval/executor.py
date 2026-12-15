"""Trusted executor-side orchestration for human tool approvals.

The model can only ask for a tool name and arguments. When the Gateway reports
that an L2 action needs a human decision, this module creates (or reuses) the
durable approval, pauses the task and the Run, and tells the executor whether a
resumed Run may retry the call with the approval token. A rejected, revoked or
expired approval fails the Run instead of silently continuing.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Mapping

from agent_platform.approval.policy import RiskLevel
from agent_platform.approval.service import ApprovalRecord, ApprovalService
from agent_platform.tools.gateway import ToolApprovalRequired

Clock = Callable[[], datetime]
ApprovalLookup = Callable[..., Awaitable[ApprovalRecord | None]]
TaskStateHook = Callable[..., Awaitable[Any]]
RunPauseHook = Callable[..., Awaitable[Any]]


class RunPausedForApproval(RuntimeError):
    """Stop graph execution after the task and Run were durably paused."""

    def __init__(self, *, approval_id: str, run_id: str) -> None:
        super().__init__(f"Run {run_id} paused pending approval {approval_id}")
        self.approval_id = approval_id
        self.run_id = run_id


class ApprovalExecutionFailed(RuntimeError):
    """A required approval was rejected, revoked, expired or already consumed."""

    def __init__(self, *, approval_id: str, status: str) -> None:
        super().__init__(f"approval {approval_id} is {status}")
        self.approval_id = approval_id
        self.status = status


@dataclass(frozen=True)
class ApprovalResolution:
    approval_id: str
    status: str
    paused: bool
    retry_approval_id: str | None = None


class ToolApprovalCoordinator:
    """Bridge between ``ToolApprovalRequired`` and durable approval state.

    All inputs are trusted executor context (tenant, Run, task, call id and the
    Gateway's exception). Nothing here is read from model output.
    """

    def __init__(
        self,
        *,
        service: ApprovalService,
        find_for_call: ApprovalLookup,
        pause_task: TaskStateHook | None = None,
        resume_task: TaskStateHook | None = None,
        pause_run: RunPauseHook | None = None,
        clock: Clock | None = None,
        ttl: timedelta = timedelta(minutes=15),
    ) -> None:
        if ttl <= timedelta(0) or ttl > timedelta(hours=24):
            raise ValueError("approval TTL must be greater than zero and at most 24 hours")
        self._service = service
        self._find_for_call = find_for_call
        self._pause_task = pause_task
        self._resume_task = resume_task
        self._pause_run = pause_run
        self._clock = clock or self._service.clock
        self._ttl = ttl

    async def resolve(
        self, *, tenant_id: str, run_id: str, task_id: str | None,
        call_id: str, actor_id: str, parameters: Mapping[str, Any],
        required: ToolApprovalRequired,
    ) -> ApprovalResolution:
        if not run_id or not call_id:
            raise ValueError("an approval requires a Run and a stable call id")
        record = await self._find_for_call(tenant_id, run_id, call_id)
        if record is None:
            await self._service.request(
                tenant_id=tenant_id, actor_id=actor_id,
                action=required.tool_name, resource=required.resource,
                parameters=dict(parameters),
                risk_level=RiskLevel.EXTERNAL_OR_IRREVERSIBLE, run_id=run_id,
                task_id=task_id, call_id=call_id, ttl=self._ttl,
            )
            # A concurrent worker may have won the unique insert; reload the
            # canonical row so both workers agree on one approval id.
            record = await self._find_for_call(tenant_id, run_id, call_id)
            if record is None:
                raise ApprovalExecutionFailed(
                    approval_id="", status="not_persisted",
                )

        # The stored approval must describe exactly the action the Gateway just
        # refused; a reused call id must never unlock a different payload.
        if (
            record.action != required.tool_name
            or record.resource != required.resource
            or record.action_hash != required.action_digest
            or record.policy_version != required.policy_version
        ):
            raise ApprovalExecutionFailed(
                approval_id=record.approval_id, status="binding_mismatch",
            )

        if record.status == "approved":
            if self._expired(record):
                return ApprovalResolution(
                    approval_id=record.approval_id, status="expired", paused=False,
                )
            if self._resume_task is not None and task_id:
                await self._resume_task(tenant_id=tenant_id, task_id=task_id)
            return ApprovalResolution(
                approval_id=record.approval_id, status="approved", paused=False,
                retry_approval_id=record.approval_id,
            )

        if record.status == "pending":
            if self._expired(record):
                return ApprovalResolution(
                    approval_id=record.approval_id, status="expired", paused=False,
                )
            await self._pause(tenant_id, run_id, task_id, record.approval_id)
            return ApprovalResolution(
                approval_id=record.approval_id, status="pending", paused=True,
            )

        # rejected / revoked / consumed: fail closed.
        return ApprovalResolution(
            approval_id=record.approval_id, status=record.status, paused=False,
        )

    async def _pause(
        self, tenant_id: str, run_id: str, task_id: str | None, approval_id: str,
    ) -> None:
        if self._pause_task is not None and task_id:
            await self._pause_task(tenant_id=tenant_id, task_id=task_id)
        if self._pause_run is not None:
            await self._pause_run(
                tenant_id=tenant_id, run_id=run_id, approval_id=approval_id,
                reason=f"human approval required for {approval_id}",
            )

    def _expired(self, record: ApprovalRecord) -> bool:
        expires_at = record.expires_at
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            return True
        return expires_at <= self._clock()
