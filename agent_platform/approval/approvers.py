"""Trusted single-owner approver detection.

Self approval is only legal when the tenant has exactly one person who can
approve the action. The count is read from durable identity tables on every
decision, so adding a second approver immediately disables self approval.
"""
from __future__ import annotations

from typing import Any, Callable

ConnectionFactory = Callable[[], Any]


async def count_active_approvers(
    connection_factory: ConnectionFactory, *,
    tenant_id: str, permission_key: str,
) -> int:
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("tenant_id is required")
    if not isinstance(permission_key, str) or not permission_key.strip():
        raise ValueError("permission_key is required")
    connection = await connection_factory()
    async with connection:
        cursor = await connection.execute(
            """SELECT COUNT(DISTINCT m.user_id) AS approvers
               FROM platform_tenant_memberships m
               JOIN platform_role_bindings b
                 ON b.tenant_id = m.tenant_id
                AND b.subject_type = 'user'
                AND b.subject_id = m.user_id::text
                AND b.revoked_at IS NULL
               JOIN platform_role_permissions rp
                 ON rp.tenant_id = b.tenant_id
                AND rp.role_id = b.role_id
               WHERE m.tenant_id = %s
                 AND m.status = 'active'
                 AND rp.permission_key = %s""",
            (tenant_id, permission_key),
        )
        row = await cursor.fetchone()
    return int(row["approvers"]) if row is not None else 0


async def tenant_has_single_approver(
    connection_factory: ConnectionFactory, *,
    tenant_id: str, permission_key: str,
) -> bool:
    return await count_active_approvers(
        connection_factory, tenant_id=tenant_id, permission_key=permission_key,
    ) == 1


async def allow_single_approver_self_approval(
    connection_factory: ConnectionFactory, *,
    tenant_id: str, permission_key: str, strict: bool,
) -> bool:
    """Kill switch that can only tighten.

    ``strict`` comes from the startup default of
    ``AGENT_PLATFORM_FINANCE_STRICT_APPROVAL``. When it is on, self approval is
    refused without even counting approvers, so a single available approver can
    never approve their own request. There is deliberately no switch that grants
    self approval: the non-strict path still requires exactly one active approver.
    """
    if strict:
        return False
    return await tenant_has_single_approver(
        connection_factory, tenant_id=tenant_id, permission_key=permission_key,
    )
