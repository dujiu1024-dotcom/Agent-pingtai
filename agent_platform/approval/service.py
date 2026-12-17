"""Tenant-scoped human approval lifecycle for supervised tool execution."""
from __future__ import annotations

import inspect
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping
from uuid import UUID, uuid4

from agent_platform.approval.policy import ActionRequest, RiskLevel
from agent_platform.observability.redaction import redact_payload, redact_text


@dataclass(frozen=True)
class ApprovalRecord:
    approval_id: str
    tenant_id: str
    run_id: str | None
    action: str
    resource: str
    risk_level: int
    action_hash: str
    requested_by: str
    decided_by: str | None
    status: str
    expires_at: datetime
    policy_version: str = "1"
    # Read-only derived value: approvals are attributed to the Run and the task
    # is resolved through run_id -> platform_runs.task_id (legacy rows fall back
    # to the stored column). The write path never sets it.
    task_id: str | None = None
    call_id: str | None = None
    # Parameters are used to write a redacted audit summary when the trusted
    # executor creates an approval; they are never returned by the HTTP API.
    parameters: Mapping[str, Any] | None = None


class ApprovalRepository:
    async def create(self, record: ApprovalRecord) -> None: ...
    async def get(self, tenant_id: str, approval_id: str) -> ApprovalRecord | None: ...
    async def list_pending(self, tenant_id: str, *, limit: int) -> list[ApprovalRecord]: ...
    async def decide(self, tenant_id: str, approval_id: str, *, approver_id: str,
                     approved: bool, now: datetime,
                     allow_self_approval: bool = False) -> bool: ...
    async def revoke(self, tenant_id: str, approval_id: str, *, actor_id: str, now: datetime, allow_admin: bool = False) -> bool: ...
    async def find_by_call(self, tenant_id: str, run_id: str, call_id: str) -> ApprovalRecord | None: ...


class ApprovalService:
    def __init__(self, repository: ApprovalRepository, *,
                 clock: Callable[[], datetime] | None = None,
                 policy_version: str = "1",
                 self_approval_allowed: Callable[[ApprovalRecord], bool] | None = None) -> None:
        if not isinstance(policy_version, str) or not policy_version.strip():
            raise ValueError("policy_version must be a non-empty trusted version")
        self.repository = repository
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.policy_version = policy_version
        # Defaults to None, which keeps the historical fail-closed rule: a
        # requester can never approve their own action. Hosts may opt in for a
        # narrowly scoped action (for example a finance self-approval switch).
        self.self_approval_allowed = self_approval_allowed

    async def request(self, *, tenant_id: str, actor_id: str, action: str,
                      resource: str, parameters: dict[str, Any],
                      risk_level: RiskLevel, run_id: str | None = None,
                      call_id: str | None = None,
                      ttl: timedelta = timedelta(minutes=15)) -> ApprovalRecord:
        """Create a pending approval.

        Attribution is the Run: ``task_id`` is never written (see migration
        119) and is derived from ``run_id -> platform_runs.task_id`` on read.
        """
        if risk_level < RiskLevel.EXTERNAL_OR_IRREVERSIBLE:
            raise ValueError("approval is only valid for high-risk actions")
        if ttl <= timedelta(0) or ttl > timedelta(hours=24):
            raise ValueError("approval TTL must be greater than zero and at most 24 hours")
        if not tenant_id or not actor_id or not action or not resource:
            raise ValueError("tenant, actor, action and resource are required")
        if call_id is not None and not call_id.strip():
            raise ValueError("call_id must not be blank when provided")
        request = ActionRequest(action=action, resource=resource,
                                parameters=parameters, actor_id=actor_id)
        record = ApprovalRecord(
            approval_id=str(uuid4()), tenant_id=tenant_id, run_id=run_id,
            action=action, resource=resource, risk_level=int(risk_level),
            action_hash=request.digest(), requested_by=actor_id,
            decided_by=None, status="pending", expires_at=self.clock() + ttl,
            policy_version=self.policy_version, call_id=call_id,
            parameters=dict(parameters),
        )
        await self.repository.create(record)
        return record

    async def get(self, *, tenant_id: str, approval_id: str) -> ApprovalRecord | None:
        if not tenant_id or not approval_id:
            raise ValueError("tenant and approval ids are required")
        return await self.repository.get(tenant_id, approval_id)

    async def pending(self, *, tenant_id: str, limit: int = 100) -> list[ApprovalRecord]:
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        return await self.repository.list_pending(tenant_id, limit=limit)

    async def revoke(self, *, tenant_id: str, approval_id: str,
                     actor_id: str, allow_admin: bool = False) -> bool:
        if not actor_id:
            raise ValueError("actor is required")
        record = await self.repository.get(tenant_id, approval_id)
        if record is None or record.status != "pending" or record.expires_at <= self.clock():
            return False
        if record.requested_by != actor_id and not allow_admin:
            raise PermissionError("only the requester or an authorized approver may revoke")
        return await self.repository.revoke(
            tenant_id, approval_id, actor_id=actor_id, now=self.clock(), allow_admin=allow_admin,
        )

    async def approved_action_hash(
        self, *, tenant_id: str, approval_id: str, request: ActionRequest,
        run_id: str | None = None,
    ) -> str | None:
        """Return a digest only when the stored approval still matches execution.

        The caller passes this value to SupervisedPolicy.evaluate. A missing,
        expired, revoked, rejected, cross-run or parameter-mismatched approval
        returns None and therefore fails closed at the policy boundary.
        """
        if (
            not isinstance(tenant_id, str) or not tenant_id.strip()
            or not isinstance(approval_id, str) or not approval_id.strip()
        ):
            raise ValueError("tenant and approval ids are required")
        record = await self.repository.get(tenant_id, approval_id)
        if record is None or record.status != "approved":
            return None
        if record.expires_at.tzinfo is None or record.expires_at.utcoffset() is None:
            return None
        if record.expires_at <= self.clock():
            return None
        if (
            record.tenant_id != tenant_id
            or record.approval_id != approval_id
            or record.requested_by != request.actor_id
            or record.action != request.action
            or record.resource != request.resource
            or record.run_id != run_id
            or record.action_hash != request.digest()
            or record.policy_version != self.policy_version
        ):
            return None
        return record.action_hash

    async def decide(self, *, tenant_id: str, approval_id: str,
                     approver_id: str, approved: bool,
                     confirm_self_approval: bool = False) -> bool:
        if not approver_id:
            raise ValueError("approver is required")
        record = await self.repository.get(tenant_id, approval_id)
        if record is None:
            return False
        target = "approved" if approved else "rejected"
        # Retries of the same decision by the same approver are idempotent so
        # the workbench can safely repeat a request after a network timeout.
        # A different decision (or a different approver) conflicts.
        if record.status == target and record.decided_by == approver_id:
            return True
        if record.status != "pending":
            return False
        allow_self_approval = False
        if record.requested_by == approver_id:
            predicate = self.self_approval_allowed
            permitted = predicate(record) if predicate is not None else False
            if inspect.isawaitable(permitted):
                permitted = await permitted
            if not permitted:
                raise PermissionError("requester cannot approve their own action")
            # 单 owner 自审批必须每次显式确认，不能默认勾选/自动通过。
            if not confirm_self_approval:
                raise PermissionError(
                    "self approval requires explicit confirmation on every decision"
                )
            allow_self_approval = True
        if record.expires_at <= self.clock():
            return False
        return await self.repository.decide(
            tenant_id, approval_id, approver_id=approver_id,
            approved=approved, now=self.clock(),
            allow_self_approval=allow_self_approval,
        )


class PostgresApprovalRepository:
    def __init__(self, connection_factory: Callable[[], Any]) -> None:
        self._connect = connection_factory

    @staticmethod
    def _record(row: dict[str, Any]) -> ApprovalRecord:
        # 归属主体是 Run：task_id 优先由 run_id join 推导，存量行回落列值。
        task_id = row.get("effective_task_id") or row.get("task_id")
        return ApprovalRecord(
            approval_id=str(row["approval_id"]), tenant_id=row["tenant_id"],
            run_id=str(row["run_id"]) if row["run_id"] else None,
            action=row["action"], resource=row["resource"],
            risk_level=row["risk_level"], action_hash=row["action_hash"],
            requested_by=row["requested_by"], decided_by=row["decided_by"],
            status=row["status"], expires_at=row["expires_at"],
            policy_version=row.get("policy_version", "1"),
            task_id=str(task_id) if task_id else None,
            call_id=row.get("call_id"),
        )

    async def create(self, record: ApprovalRecord) -> None:
        connection = await self._connect()
        async with connection:
            async with connection.transaction():
                # 不写 task_id：审批只按 run 关联，任务关联靠读时 join 推导。
                await connection.execute(
                    """INSERT INTO platform_approvals
                    (tenant_id,approval_id,run_id,action,resource,risk_level,action_hash,
                     requested_by,status,expires_at,policy_version,call_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s,%s,%s)
                    ON CONFLICT (tenant_id,run_id,call_id) WHERE call_id IS NOT NULL
                    DO NOTHING""",
                    (record.tenant_id, UUID(record.approval_id),
                     UUID(record.run_id) if record.run_id else None,
                     record.action, record.resource, record.risk_level,
                     record.action_hash, record.requested_by, record.expires_at,
                     record.policy_version, record.call_id),
                )
                safe_parameters = json.dumps(
                    redact_payload(dict(record.parameters or {}), max_text_chars=200),
                    ensure_ascii=False, sort_keys=True,
                )
                detail = redact_text(
                    f"risk_level={record.risk_level};action={record.action};"
                    f"parameters={safe_parameters}",
                    max_chars=2000,
                )
                await connection.execute(
                    """INSERT INTO platform_tool_audit
                       (tenant_id,actor_id,action,resource,action_digest,outcome,detail,run_id)
                       VALUES (%s,%s,'approval.request',%s,%s,'started',%s,%s)""",
                    (record.tenant_id,record.requested_by,
                     f"approval:{record.approval_id}",record.action_hash,
                     detail, record.run_id),
                )

    async def find_by_call(
        self, tenant_id: str, run_id: str, call_id: str,
    ) -> ApprovalRecord | None:
        if not run_id or not call_id:
            return None
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                """SELECT a.*, COALESCE(r.task_id, a.task_id::text) AS effective_task_id
                   FROM platform_approvals a
                   LEFT JOIN platform_runs r
                     ON r.tenant_id=a.tenant_id AND r.run_id=a.run_id
                   WHERE a.tenant_id=%s AND a.run_id=%s AND a.call_id=%s
                   ORDER BY a.created_at DESC LIMIT 1""",
                (tenant_id, UUID(run_id), call_id),
            )
            row = await cursor.fetchone()
        return self._record(row) if row else None

    async def get(self, tenant_id: str, approval_id: str) -> ApprovalRecord | None:
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                """SELECT a.*, COALESCE(r.task_id, a.task_id::text) AS effective_task_id
                   FROM platform_approvals a
                   LEFT JOIN platform_runs r
                     ON r.tenant_id=a.tenant_id AND r.run_id=a.run_id
                   WHERE a.tenant_id=%s AND a.approval_id=%s""",
                (tenant_id, UUID(approval_id)),
            )
            row = await cursor.fetchone()
        return self._record(row) if row else None

    async def list_pending(self, tenant_id: str, *, limit: int) -> list[ApprovalRecord]:
        connection = await self._connect()
        async with connection:
            async with connection.transaction():
                expired_cursor = await connection.execute(
                    """UPDATE platform_approvals
                       SET status='expired',decided_at=now()
                       WHERE tenant_id=%s AND status='pending' AND expires_at<=now()
                       RETURNING approval_id,action,resource,action_hash,run_id""",
                    (tenant_id,),
                )
                expired_rows = await expired_cursor.fetchall()
                for expired in expired_rows:
                    await connection.execute(
                        """INSERT INTO platform_tool_audit
                           (tenant_id,actor_id,action,resource,action_digest,outcome,detail,run_id)
                           VALUES (%s,'platform-system','approval.expire',%s,%s,'failed',%s,%s)""",
                        (tenant_id,f"approval:{expired['approval_id']}",expired["action_hash"],
                         f"expired;action={expired['action']};resource={expired['resource']}",
                         str(expired["run_id"]) if expired["run_id"] else None),
                    )
                cursor = await connection.execute(
                    """SELECT a.*, COALESCE(r.task_id, a.task_id::text) AS effective_task_id
                    FROM platform_approvals a
                    LEFT JOIN platform_runs r
                      ON r.tenant_id=a.tenant_id AND r.run_id=a.run_id
                    WHERE a.tenant_id=%s AND a.status='pending' AND a.expires_at>now()
                    ORDER BY a.created_at ASC LIMIT %s""", (tenant_id, limit),
                )
                rows = await cursor.fetchall()
        return [self._record(row) for row in rows]

    async def revoke(self, tenant_id: str, approval_id: str, *,
                     actor_id: str, now: datetime, allow_admin: bool = False) -> bool:
        connection = await self._connect()
        async with connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    """UPDATE platform_approvals
                       SET status='revoked',revoked_by=%s,revoked_at=%s
                       WHERE tenant_id=%s AND approval_id=%s
                         AND status='pending' AND expires_at>%s
                         AND (requested_by=%s OR %s)
                       RETURNING action,resource,action_hash,run_id""",
                    (actor_id,now,tenant_id,UUID(approval_id),now,actor_id,allow_admin),
                )
                row = await cursor.fetchone()
                if row is None:
                    return False
                await connection.execute(
                    """INSERT INTO platform_tool_audit
                       (tenant_id,actor_id,action,resource,action_digest,outcome,detail,run_id)
                       VALUES (%s,%s,'approval.revoke',%s,%s,'succeeded',%s,%s)""",
                    (tenant_id,actor_id,f"approval:{approval_id}",row["action_hash"],
                     f"revoked;action={row['action']};resource={row['resource']}",
                     str(row["run_id"]) if row["run_id"] else None),
                )
                return True

    async def decide(self, tenant_id: str, approval_id: str, *, approver_id: str,
                     approved: bool, now: datetime,
                     allow_self_approval: bool = False) -> bool:
        connection = await self._connect()
        async with connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    """UPDATE platform_approvals
                    SET status=%s, decided_by=%s, decided_at=%s
                    WHERE tenant_id=%s AND approval_id=%s
                      AND status='pending' AND expires_at>%s
                      AND (%s OR requested_by<>%s)
                    RETURNING approval_id,action,resource,action_hash,run_id""",
                    ("approved" if approved else "rejected", approver_id, now,
                     tenant_id, UUID(approval_id), now,
                     allow_self_approval, approver_id),
                )
                row = await cursor.fetchone()
                if row is None:
                    return False
                await connection.execute(
                    """INSERT INTO platform_tool_audit
                       (tenant_id,actor_id,action,resource,action_digest,outcome,detail,run_id)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (tenant_id,approver_id,
                     "approval.approve" if approved else "approval.reject",
                     f"approval:{approval_id}",row["action_hash"],
                     "succeeded" if approved else "denied",
                     f"decision={'approved' if approved else 'rejected'};action={row['action']};resource={row['resource']}"
                     + (";self_approval=true;self_approval_reason=single_available_approver"
                        if allow_self_approval else ""),
                     str(row["run_id"]) if row["run_id"] else None),
                )
                await connection.execute(
                    """INSERT INTO platform_identity_audit
                       (tenant_id,actor_id,action,subject_id,outcome,detail)
                       VALUES (%s,%s,'approval.decision',%s,'succeeded',%s::jsonb)""",
                    (tenant_id, approver_id, approval_id, json.dumps({
                        "approval_id": approval_id,
                        "decision": "approved" if approved else "rejected",
                        "action": row["action"],
                        "resource": row["resource"],
                        "run_id": str(row["run_id"]) if row["run_id"] else None,
                        "self_approval": bool(allow_self_approval),
                        "self_approval_reason": (
                            "single_available_approver" if allow_self_approval else None
                        ),
                    })),
                )
                return True
