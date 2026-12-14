"""Bind the deployment Run graph to ``SupervisedToolGateway``.

Every model-requested tool call must pass the gateway so role checks, trusted
resource resolution, risk policy, one-time approval consumption, side-effect
idempotency and write-ahead audit apply to real traffic instead of only tests.

The identity used here is server-side: tenant/run/agent come from the Run task
record, ``actor_id`` is the Run's ``created_by`` and ``call_id`` is the model's
tool-call id (or a generated unique id). Models cannot supply any of them.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4

from agent_platform.approval.postgres import PostgresApprovalVerifier, PostgresAuditSink
from agent_platform.tools.gateway import (
    SupervisedToolGateway,
    ToolDefinition,
    ToolExecutionDenied,
)
from agent_platform.tools.idempotency import PostgresToolEffectStore

logger = logging.getLogger("agent_platform.deploy.tools")


def _contextual_handler(
    handler: Callable[[Mapping[str, Any]], Any], *, session_id: str | None,
) -> Callable[[Mapping[str, Any], Any], Any]:
    """Inject trusted Run context that handlers cannot receive from the model."""

    async def _call(arguments: Mapping[str, Any], context: Any) -> Any:
        augmented = dict(arguments)
        augmented["_tenant_id"] = context.tenant_id
        augmented["_run_id"] = context.run_id or ""
        augmented["_agent_id"] = context.agent_id or ""
        if session_id:
            augmented["_session_id"] = session_id
        return await handler(augmented)

    return _call


def build_run_tool_gateway(
    *,
    tools: Sequence[ToolDefinition],
    connection_factory: Callable[[], Any],
    session_id: str | None = None,
    approval_verifier: Any | None = None,
    audit_sink: Any | None = None,
    idempotency_store: Any | None = None,
) -> SupervisedToolGateway:
    """Build the per-Run gateway over the run's pinned registry tool set.

    ``approval_verifier``/``audit_sink``/``idempotency_store`` are test seams;
    production always uses the PostgreSQL-backed implementations so approval,
    audit and idempotency survive worker restarts.
    """
    wrapped: list[ToolDefinition] = []
    for tool in tools:
        if tool.contextual_handler is not None:
            wrapped.append(tool)
        else:
            wrapped.append(replace(
                tool,
                contextual_handler=_contextual_handler(tool.handler, session_id=session_id),
            ))
    return SupervisedToolGateway(
        tools=tuple(wrapped),
        approval_verifier=approval_verifier or PostgresApprovalVerifier(connection_factory),
        audit_sink=audit_sink or PostgresAuditSink(connection_factory),
        idempotency_store=idempotency_store or PostgresToolEffectStore(connection_factory),
    )


def tool_schemas_for_llm(tools: Sequence[ToolDefinition]) -> list[dict[str, Any]]:
    """Expose exactly the Run-pinned tools the gateway is able to execute."""
    schemas: list[dict[str, Any]] = []
    for tool in tools:
        schemas.append({
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or tool.name,
                "parameters": dict(tool.input_schema or {"type": "object", "properties": {}}),
            },
        })
    return schemas


async def invoke_tool(
    gateway: SupervisedToolGateway,
    *,
    tenant_id: str,
    actor_id: str,
    actor_roles: Sequence[str],
    run_id: str,
    agent_id: str,
    tool_name: str,
    arguments: Mapping[str, Any],
    call_id: str | None,
    approval_id: str | None = None,
    correlation_id: str | None = None,
) -> Any:
    """Execute one model tool call through the gateway.

    Returns a JSON-serialisable payload for the model. A denial is reported as
    a denied result after the gateway wrote its audit row. Unexpected failures
    (including an unavailable audit sink) are logged and reported as "not
    executed" — the handler must never run when the audit write-ahead failed.
    """
    if not actor_id or not actor_id.strip():
        return {
            "error": "Run 缺少执行者身份（created_by），工具未执行",
            "tool": tool_name,
            "denied": True,
        }
    resolved_call_id = (call_id or "").strip() or uuid4().hex
    try:
        return await gateway.call_resolved(
            tenant_id=tenant_id,
            actor_id=actor_id,
            actor_roles=tuple(actor_roles),
            tool_name=tool_name,
            arguments=dict(arguments),
            approval_id=approval_id,
            run_id=run_id,
            agent_id=agent_id,
            call_id=resolved_call_id,
            correlation_id=correlation_id,
        )
    except ToolExecutionDenied as exc:
        return {
            "error": f"工具调用被拒绝：{exc}",
            "tool": tool_name,
            "denied": True,
        }
    except Exception as exc:
        logger.error(
            "tool %s aborted before/after execution (run=%s actor=%s): %s: %s",
            tool_name, run_id, actor_id, type(exc).__name__, exc,
        )
        return {
            "error": f"工具未执行：{type(exc).__name__}: {exc}",
            "tool": tool_name,
            "failed": True,
        }
