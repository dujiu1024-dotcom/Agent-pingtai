"""Production composition factory for the platform HTTP API."""
from __future__ import annotations

import os
from typing import Any, Sequence
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from agent_platform.api.approvals import create_approval_router
from agent_platform.api.audit import create_audit_router
from agent_platform.api.batch import create_batch_router
from agent_platform.api.blackboard import create_blackboard_router
from agent_platform.api.bootstrap import create_bootstrap_router
from agent_platform.api.connectors import create_connectors_router
from agent_platform.api.contract import (
    API_V1_PREFIX,
    ApiV1CompatibilityMiddleware,
    PublicApiContractASGIMiddleware,
    error_for_http_status,
)
from agent_platform.api.evaluation_rollout import create_evaluation_rollout_router
from agent_platform.api.extension_publishers import create_extension_publisher_router
from agent_platform.api.finance import create_finance_router
from agent_platform.api.graph import create_graph_router
from agent_platform.api.health import create_health_router
from agent_platform.api.identity import create_identity_router
from agent_platform.api.identity_context import IdentityContextResolver
from agent_platform.api.knowledge_memory import create_knowledge_memory_router
from agent_platform.api.knowledge_upload import create_knowledge_upload_router
from agent_platform.api.ledger import create_ledger_router
from agent_platform.api.localization import create_locale_preferences_router
from agent_platform.api.notifications import create_notifications_router
from agent_platform.api.observability import create_observability_router
from agent_platform.api.office import OfficeStateService, create_office_router
from agent_platform.api.prompts import create_prompt_registry_router
from agent_platform.api.quota_admin import create_quota_admin_router
from agent_platform.api.quotas import create_quota_reporting_router
from agent_platform.api.rag_playground import create_rag_playground_router
from agent_platform.api.registry import create_registry_router
from agent_platform.api.replay import create_run_replay_router
from agent_platform.api.runs import create_runs_router
from agent_platform.api.sessions import create_sessions_router
from agent_platform.api.tool_skill_evaluation import create_tool_skill_evaluation_router
from agent_platform.api.webhook_deliveries import create_webhook_delivery_admin_router
from agent_platform.api.webhooks import create_webhook_admin_router
from agent_platform.api.workbench import create_workbench_router
from agent_platform.api.workflow_compiler import create_workflow_compiler_router
from agent_platform.configuration.environment import parse_allowed_origins
from agent_platform.control_plane.agent_routing import (
    AgentRoutingService,
    PostgresAgentRoutingRepository,
)
from agent_platform.events.admin import WebhookSubscriptionService
from agent_platform.identity.http import (
    IdentityASGIMiddleware,
    RedisSlidingWindowRateLimiter,
)
from agent_platform.identity.models import Principal
from agent_platform.identity.service import IdentityService
from agent_platform.knowledge.rag import RAGService
from agent_platform.knowledge.service import KnowledgeService
from agent_platform.memory.extraction import MemoryExtractionService
from agent_platform.memory.service import MemoryService
from agent_platform.observability.trace_middleware import TraceContextASGIMiddleware
from agent_platform.security.audit_http import AuditRequestASGIMiddleware
from agent_platform.web.app import create_platform_web_router


async def _principal_from_request(request: Any) -> Any:
    principal = getattr(request.state, "identity.principal", None)
    if not isinstance(principal, Principal):
        from fastapi import HTTPException
        raise HTTPException(401, "authentication required")
    return principal


def create_platform_app(
    *,
    identity: IdentityService,
    identity_repository: Any,
    knowledge: KnowledgeService,
    memory: MemoryService,
    redis: Any,
    allowed_origins: Sequence[str],
    service_identity: Any | None = None,
    rag: RAGService | None = None,
    rag_playground_resolver: Any | None = None,
    rag_playground_embedding_models: Sequence[str] = (),
    memory_extraction: MemoryExtractionService | None = None,
    memory_expiry_worker: Any | None = None,
    memory_deletion_worker: Any | None = None,
    registry_service_resolver: Any | None = None,
    session_service_resolver: Any | None = None,
    registry_authorizer: Any | None = None,
    workflow_compiler_resolver: Any | None = None,
    tool_mcp_checker_resolver: Any | None = None,
    skill_dependency_reviewer_resolver: Any | None = None,
    tool_skill_evaluation_authorizer: Any | None = None,
    session_authorizer: Any | None = None,
    connector_service_resolver: Any | None = None,
    connector_authorizer: Any | None = None,
    connector_sync_worker: Any | None = None,
    connector_cleanup_worker: Any | None = None,
    run_lifecycle_resolver: Any | None = None,
    run_replay_resolver: Any | None = None,
    run_authorizer: Any | None = None,
    run_intervention_resolver: Any | None = None,
    run_detail_resolver: Any | None = None,
    run_budget_ledger_resolver: Any | None = None,
    run_budget_audit_reader: Any | None = None,
    run_executor_resolver: Any | None = None,
    run_pause_executor_resolver: Any | None = None,
    tool_effect_reconciliation_resolver: Any | None = None,
    approval_service: Any | None = None,
    approval_lifecycle_resolver: Any | None = None,
    approval_authorizer: Any | None = None,
    approval_risk_resolver: Any | None = None,
    local_principal_resolver: Any | None = None,
    metrics_exporter: Any | None = None,
    operational_health_monitor: Any | None = None,
    alert_store: Any | None = None,
    alert_manage_authorizer: Any | None = None,
    evaluation_repository: Any | None = None,
    evaluation_dataset_repository: Any | None = None,
    evaluation_run_service: Any | None = None,
    evaluation_comparison_service: Any | None = None,
    evaluation_worker: Any | None = None,
    evaluation_manage_authorizer: Any | None = None,
    evaluation_review_authorizer: Any | None = None,
    connection_factory: Any | None = None,
    evaluation_rollout_bridge: Any | None = None,
    evaluation_rollout_authorizer: Any | None = None,
    prompt_registry: Any | None = None,
    prompt_manage_authorizer: Any | None = None,
    prompt_evaluation_gate: Any | None = None,
    alert_dispatch_worker: Any | None = None,
    alert_evaluation_worker: Any | None = None,
    audit_reader: Any | None = None,
    identity_audit_reader: Any | None = None,
    audit_authorizer: Any | None = None,
    audit_request_sink: Any | None = None,
    audit_actor_resolver: Any | None = None,
    audit_null_actor_tenant_resolver: Any | None = None,
    resource_audit_writer: Any | None = None,
    quota_store: Any | None = None,
    quota_reporting_store: Any | None = None,
    quota_service: Any | None = None,
    quota_reservation_worker: Any | None = None,
    quota_manage_authorizer: Any | None = None,
    quota_scope_authorizer: Any | None = None,
    quota_audit_writer: Any | None = None,
    quota_policy_service: Any | None = None,
    quota_default_policy_authorizer: Any | None = None,
    quota_policy_scope_authorizer: Any | None = None,
    webhook_admin_service: WebhookSubscriptionService | None = None,
    webhook_admin_authorizer: Any | None = None,
    webhook_delivery_store: Any | None = None,
    webhook_delivery_authorizer: Any | None = None,
    webhook_delivery_replay_service: Any | None = None,
    webhook_delivery_worker: Any | None = None,
    outbox_relay_worker: Any | None = None,
    memory_extraction_event_worker: Any | None = None,
    task_service_resolver: Any | None = None,
    task_authorizer: Any | None = None,
    batch_service_resolver: Any | None = None,
    batch_authorizer: Any | None = None,
    task_worker: Any | None = None,
    blackboard_repository_resolver: Any | None = None,
    blackboard_authorizer: Any | None = None,
    blackboard_evidence_verifier: Any | None = None,
    blackboard_event_replay_resolver: Any | None = None,
    graph_query_service_resolver: Any | None = None,
    graph_read_authorizer: Any | None = None,
    graph_governance_resolver: Any | None = None,
    graph_visualization_url: str | None = None,
    readiness_checks: Any | None = None,
    locale_preference_service: Any | None = None,
    locale_manage_authorizer: Any | None = None,
    finance_service_resolver: Any | None = None,
    finance_authorizer: Any | None = None,
    finance_approval_service: Any | None = None,
    finance_approval_verifier: Any | None = None,
    finance_audit_writer: Any | None = None,
    ledger_company_resolver: Any | None = None,
    ledger_cost_resolver: Any | None = None,
    ledger_unified_resolver: Any | None = None,
    ledger_authorizer: Any | None = None,
    publisher_key_registry: Any | None = None,
    publisher_key_authorizer: Any | None = None,
    auth_enabled: Any = ...,
    office_state_service: OfficeStateService | None = None,
    office_tenant_resolver: Any | None = None,
    bootstrap_capabilities: Sequence[str] = (),
) -> FastAPI:
    """Assemble auth middleware, identity routes, and tenant-aware business routes.

    A shared Redis limiter and an explicit HTTPS Origin allowlist are mandatory
    so multi-instance deployments do not silently fall back to process-local
    security controls.
    """
    # Environment override for auth_enabled (takes precedence over default
    # when the caller did not explicitly pass a truthy auth_enabled).
    _env_auth = os.environ.get("AUTH_ENABLED")
    _auth_explicit = auth_enabled is not ...
    if _env_auth is not None:
        _v = _env_auth.strip().lower()
        if _v in ("1", "true", "yes", "on"):
            auth_enabled = True
        elif _v in ("0", "false", "no", "off"):
            auth_enabled = False
        else:
            raise ValueError(f"AUTH_ENABLED must be a boolean, got {_env_auth!r}")
    elif not _auth_explicit:
        # Default: auth disabled if identity is not provided.
        auth_enabled = identity is not None
    # auth_enabled 必须是 bool
    auth_enabled = bool(auth_enabled) if not isinstance(auth_enabled, bool) else auth_enabled

    if auth_enabled and identity is None and identity_repository is None and local_principal_resolver is None:
        raise ValueError("auth_enabled=True requires identity service")
    if isinstance(allowed_origins, str):
        raise ValueError("allowed_origins must be a sequence of exact origins")
    # 与 production_config / Identity 中间件共用同一套 origin 解析实现：
    # 生产域名必须是精确 HTTPS，回环地址允许 HTTP（Identity 中间件本就信任本机来源）。
    try:
        origins = parse_allowed_origins(allowed_origins, allow_localhost_http=True)
    except ValueError as exc:
        raise ValueError("allowed_origins must contain exact HTTPS origins only") from exc
    if not origins:
        raise ValueError("at least one exact HTTPS allowed_origin is required")

    audit_request_configured = any(value is not None for value in (
        audit_request_sink, audit_actor_resolver, audit_null_actor_tenant_resolver,
    ))
    if audit_request_configured and (
        audit_request_sink is None
        or (audit_actor_resolver is None and audit_null_actor_tenant_resolver is None)
        or (auth_enabled and audit_actor_resolver is None)
    ):
        raise ValueError(
            "audit sink and a mode-appropriate actor/instance resolver must be configured"
        )

    app = FastAPI(
        title="Agent Platform API",
        version="1.0.0",
        description="Versioned tenant-scoped API. See docs/api-contract.md for the public contract.",
    )
    app.state.auth_enabled = auth_enabled
    app.add_middleware(ApiV1CompatibilityMiddleware)

    @app.exception_handler(HTTPException)
    async def public_http_error(request: Request, exc: HTTPException) -> JSONResponse:
        if not request.url.path.startswith(API_V1_PREFIX):
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers)
        error = error_for_http_status(
            exc.status_code,
            "The request was rejected" if exc.status_code < 500 else "The request could not be completed",
            request_id=getattr(request.state, "api.request_id", None),
        )
        return JSONResponse(status_code=exc.status_code, content=error.to_dict(), headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def public_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        if not request.url.path.startswith(API_V1_PREFIX):
            return JSONResponse(status_code=422, content={"detail": exc.errors()})
        error = error_for_http_status(
            422, "Request validation failed",
            request_id=getattr(request.state, "api.request_id", None),
        )
        return JSONResponse(status_code=422, content=error.to_dict())
    app.include_router(create_platform_web_router())
    # Add request auditing before Identity middleware so it executes inside the
    # authenticated identity boundary and sees the verified principal.
    if audit_request_configured:
        app.add_middleware(
            AuditRequestASGIMiddleware,
            sink=audit_request_sink,
            resolve_actor=audit_actor_resolver or (lambda principal: None),
            resolve_null_actor_tenant=audit_null_actor_tenant_resolver,
        )
    app.add_middleware(
        IdentityASGIMiddleware,
        identity=identity,
        service_identity=service_identity,
        allowed_origins=origins,
        protected_paths=(("/api", "/auth") if auth_enabled else ("/auth",)),
        auth_enabled=auth_enabled,
        login_rate_limiter=RedisSlidingWindowRateLimiter(redis),
        local_principal=local_principal_resolver,
    )
    app.add_middleware(TraceContextASGIMiddleware)
    # Outer middleware also covers authentication failures returned before routing.
    app.add_middleware(
        PublicApiContractASGIMiddleware,
        rate_limiter=RedisSlidingWindowRateLimiter(redis, key_prefix="platform:api:rate:"),
        limit=120,
        window_seconds=60,
    )
    if identity is not None:
        app.include_router(create_identity_router(
            identity=identity, connection_factory=connection_factory,
        ))
    advertised_capabilities = set(bootstrap_capabilities)
    if auth_enabled and prompt_registry is not None and prompt_manage_authorizer is not None:
        advertised_capabilities.add("prompt_management")
    if office_state_service is not None:
        advertised_capabilities.add("office")
    app.include_router(create_bootstrap_router(
        auth_enabled=auth_enabled, capabilities=sorted(advertised_capabilities),
    ))
    if office_state_service is not None:
        app.include_router(create_office_router(
            service=office_state_service, resolve_tenant=office_tenant_resolver,
        ))
    app.include_router(
        create_health_router(
            readiness_checks=(
                readiness_checks
                if readiness_checks is not None
                else ({"redis": redis.ping} if callable(getattr(redis, "ping", None)) else {})
            )
        )
    )
    evaluation_configured = any(value is not None for value in (
        evaluation_repository, evaluation_dataset_repository, evaluation_run_service,
    ))
    if evaluation_configured and evaluation_manage_authorizer is None:
        raise ValueError(
            "evaluation services and evaluation manager authorizer must be configured together"
        )
    if evaluation_comparison_service is not None and evaluation_manage_authorizer is None:
        raise ValueError("evaluation comparison service requires the evaluation manager authorizer")
    observability_api_configured = any(value is not None for value in (
        metrics_exporter, operational_health_monitor, alert_store, evaluation_repository,
        evaluation_dataset_repository, evaluation_run_service, evaluation_comparison_service,
    ))
    evaluation_rollout_configured = any(value is not None for value in (
        evaluation_rollout_bridge, evaluation_rollout_authorizer,
    ))
    if evaluation_rollout_configured:
        if (
            evaluation_rollout_bridge is None or evaluation_rollout_authorizer is None
            or resource_audit_writer is None
        ):
            raise ValueError(
                "evaluation rollout bridge, authorizer and audit writer must be configured together"
            )
        app.include_router(create_evaluation_rollout_router(
            bridge=evaluation_rollout_bridge,
            authorize=evaluation_rollout_authorizer,
            audit_writer=resource_audit_writer,
        ))
    if observability_api_configured:
        app.include_router(create_observability_router(
            metrics=metrics_exporter,
            operational_health_monitor=operational_health_monitor,
            alert_store=alert_store,
            authorize_alert_manage=alert_manage_authorizer,
            evaluation_repository=evaluation_repository,
            evaluation_dataset_repository=evaluation_dataset_repository,
            evaluation_run_service=evaluation_run_service,
            evaluation_comparison_service=evaluation_comparison_service,
            authorize_eval_manage=evaluation_manage_authorizer,
            authorize_eval_review=evaluation_review_authorizer,
            connection_factory=connection_factory,
        ))
    if connection_factory is not None:
        from agent_platform.api.admin import create_admin_router
        app.include_router(create_admin_router(
            connection_factory=connection_factory,
            identity_repository=identity_repository,
        ))
    prompt_registry_configured = any(value is not None for value in (
        prompt_registry, prompt_manage_authorizer, prompt_evaluation_gate,
    ))
    if prompt_registry_configured:
        if not auth_enabled:
            raise ValueError("Prompt Registry requires auth_enabled=True")
        if prompt_registry is None or prompt_manage_authorizer is None:
            raise ValueError(
                "prompt registry and prompt manager authorizer must be configured together"
            )
        app.include_router(create_prompt_registry_router(
            registry=prompt_registry, authorize=prompt_manage_authorizer,
            evaluate_gate=prompt_evaluation_gate,
        ))
    if identity_repository is not None:
        app.include_router(create_knowledge_memory_router(
            knowledge=knowledge,
            memory=memory,
            rag=rag,
            memory_extraction=memory_extraction,
            identity_repository=identity_repository,
        ))
        app.include_router(create_knowledge_upload_router(
            knowledge=knowledge,
            resolve_principal=IdentityContextResolver(identity_repository).knowledge,
        ))
    rag_playground_configured = rag_playground_resolver is not None
    if rag_playground_configured:
        if not rag_playground_embedding_models:
            raise ValueError("RAG playground requires configured embedding model IDs")
        knowledge_principal_resolver = IdentityContextResolver(identity_repository).knowledge
        app.include_router(create_rag_playground_router(
            resolve_principal=knowledge_principal_resolver,
            resolve_rag=rag_playground_resolver,
            embedding_models=rag_playground_embedding_models,
        ))
    elif rag_playground_embedding_models:
        raise ValueError("RAG playground embedding models require a RAG resolver")
    publisher_keys_configured = any(value is not None for value in (
        publisher_key_registry, publisher_key_authorizer,
    ))
    if publisher_keys_configured:
        if publisher_key_registry is None or publisher_key_authorizer is None:
            raise ValueError("publisher key registry and authorizer must be configured together")
        if not callable(getattr(publisher_key_registry, "resolve", None)):
            raise ValueError("publisher key registry must expose resolve() for extension runtime use")
        publisher_audit_writer = resource_audit_writer or audit_request_sink
        if publisher_audit_writer is None:
            raise ValueError("publisher key management requires an append-only audit writer")
        app.state.trusted_publisher_key_resolver = publisher_key_registry
        app.include_router(create_extension_publisher_router(
            registry=publisher_key_registry,
            authorize_manage=publisher_key_authorizer,
            audit_writer=publisher_audit_writer,
        ))
    else:
        app.state.trusted_publisher_key_resolver = None

    registry_configured = any(value is not None for value in (registry_service_resolver, registry_authorizer))
    sessions_configured = any(value is not None for value in (session_service_resolver, session_authorizer))
    if registry_configured:
        if registry_service_resolver is None or registry_authorizer is None:
            raise ValueError("registry service resolver and authorizer must be configured together")
        app.include_router(create_registry_router(
            resolve_principal=_principal_from_request,
            resolve_service=registry_service_resolver,
            authorize=registry_authorizer,
            resolve_workflow_compiler=workflow_compiler_resolver,
        ))
    if workflow_compiler_resolver is not None:
        if registry_service_resolver is None or registry_authorizer is None:
            raise ValueError(
                "Workflow compiler requires the tenant-scoped registry resolver and authorizer"
            )
        app.include_router(create_workflow_compiler_router(
            resolve_principal=_principal_from_request,
            resolve_registry=registry_service_resolver,
            resolve_compiler=workflow_compiler_resolver,
            authorize=registry_authorizer,
        ))
    tool_skill_evaluation_configured = any(value is not None for value in (
        tool_mcp_checker_resolver, skill_dependency_reviewer_resolver,
        tool_skill_evaluation_authorizer,
    ))
    if tool_skill_evaluation_configured:
        if any(value is None for value in (
            registry_service_resolver, registry_authorizer,
            tool_mcp_checker_resolver, skill_dependency_reviewer_resolver,
            tool_skill_evaluation_authorizer, resource_audit_writer,
        )):
            raise ValueError(
                "Tool/MCP checker, Skill reviewer, resource/version authorizers, registry resolver and audit writer must be configured together"
            )
        app.include_router(create_tool_skill_evaluation_router(
            resolve_principal=_principal_from_request,
            resolve_registry=registry_service_resolver,
            authorize=registry_authorizer,
            authorize_version=tool_skill_evaluation_authorizer,
            resolve_mcp_checker=tool_mcp_checker_resolver,
            resolve_skill_reviewer=skill_dependency_reviewer_resolver,
            audit_writer=resource_audit_writer,
        ))
    if sessions_configured:
        if session_service_resolver is None or session_authorizer is None:
            raise ValueError("session service resolver and authorizer must be configured together")
        memory_context_resolver = IdentityContextResolver(identity_repository)
        app.include_router(create_sessions_router(
            resolve_principal=_principal_from_request,
            resolve_service=session_service_resolver,
            authorize=session_authorizer,
            memory_extraction=memory_extraction,
            resolve_memory_principal=(
                memory_context_resolver.memory if memory_extraction is not None else None
            ),
            audit_writer=resource_audit_writer or audit_request_sink,
        ))
    task_center_configured = any(value is not None for value in (
        task_service_resolver, task_authorizer, task_worker,
    ))
    if task_center_configured and any(value is None for value in (
        task_service_resolver, task_authorizer, task_worker,
    )):
        raise ValueError(
            "task service resolver, authorizer and durable task worker must be configured together"
        )
    if task_center_configured:
        if not callable(getattr(task_worker, "start", None)) or not callable(
            getattr(task_worker, "stop", None)
        ):
            raise ValueError("task_worker must expose async start() and stop() lifecycle methods")
        app.router.on_startup.append(task_worker.start)
        app.router.on_shutdown.append(task_worker.stop)

    # B2-02：任务未显式指定 Agent 时，使用四级确定性路由。
    # 没有数据库连接工厂的测试组合不挂路由，缺 agent_id 仍按原契约返回 400。
    resolve_agent_routing = None
    if task_center_configured and connection_factory is not None:
        async def resolve_agent_routing(principal: Principal) -> AgentRoutingService:
            return AgentRoutingService(PostgresAgentRoutingRepository(
                tenant_id=principal.tenant_id,
                connection_factory=connection_factory,
            ))
    if memory_expiry_worker is not None:
        if not callable(getattr(memory_expiry_worker, "start", None)) or not callable(
            getattr(memory_expiry_worker, "stop", None)
        ):
            raise ValueError("memory_expiry_worker must expose async start() and stop()")
        app.router.on_startup.append(memory_expiry_worker.start)
        app.router.on_shutdown.append(memory_expiry_worker.stop)
    if memory_deletion_worker is not None:
        if not callable(getattr(memory_deletion_worker, "start", None)) or not callable(
            getattr(memory_deletion_worker, "stop", None)
        ):
            raise ValueError("memory_deletion_worker must expose async start() and stop()")
        app.router.on_startup.append(memory_deletion_worker.start)
        app.router.on_shutdown.append(memory_deletion_worker.stop)
    if quota_reservation_worker is not None:
        if not callable(getattr(quota_reservation_worker, "start", None)) or not callable(
            getattr(quota_reservation_worker, "stop", None)
        ):
            raise ValueError("quota_reservation_worker must expose async start() and stop()")
        app.router.on_startup.append(quota_reservation_worker.start)
        app.router.on_shutdown.append(quota_reservation_worker.stop)
    if alert_dispatch_worker is not None:
        if not callable(getattr(alert_dispatch_worker, "start", None)) or not callable(
            getattr(alert_dispatch_worker, "stop", None)
        ):
            raise ValueError("alert_dispatch_worker must expose async start() and stop()")
        app.router.on_startup.append(alert_dispatch_worker.start)
        app.router.on_shutdown.append(alert_dispatch_worker.stop)
    if evaluation_worker is not None:
        if not callable(getattr(evaluation_worker, "start", None)) or not callable(
            getattr(evaluation_worker, "stop", None)
        ):
            raise ValueError("evaluation_worker must expose async start() and stop()")
        app.router.on_startup.append(evaluation_worker.start)
        app.router.on_shutdown.append(evaluation_worker.stop)
    if alert_evaluation_worker is not None:
        if not callable(getattr(alert_evaluation_worker, "start", None)) or not callable(
            getattr(alert_evaluation_worker, "stop", None)
        ):
            raise ValueError("alert_evaluation_worker must expose async start() and stop()")
        app.router.on_startup.append(alert_evaluation_worker.start)
        app.router.on_shutdown.append(alert_evaluation_worker.stop)
    blackboard_configured = any(value is not None for value in (
        blackboard_repository_resolver, blackboard_authorizer,
        blackboard_evidence_verifier, blackboard_event_replay_resolver,
    ))
    if blackboard_configured and any(value is None for value in (
        blackboard_repository_resolver, blackboard_authorizer,
    )):
        raise ValueError("Blackboard repository resolver and authorizer must be configured together")
    batch_api_configured = batch_service_resolver is not None
    if batch_api_configured and task_authorizer is None and batch_authorizer is None:
        raise ValueError("batch service resolver requires a batch or workbench task authorizer")
    graph_configured = any(value is not None for value in (
        graph_query_service_resolver, graph_read_authorizer,
    ))
    if graph_configured and (
        graph_query_service_resolver is None or graph_read_authorizer is None
    ):
        raise ValueError("graph query service resolver and graph read authorizer must be configured together")
    if graph_visualization_url is not None:
        parsed_graph_url = urlsplit(graph_visualization_url)
        if (
            not graph_configured or parsed_graph_url.scheme != "https"
            or not parsed_graph_url.hostname or parsed_graph_url.username is not None
            or parsed_graph_url.password is not None or parsed_graph_url.query or parsed_graph_url.fragment
        ):
            raise ValueError("graph_visualization_url requires graph API configuration and an HTTPS URL without credentials or fragment")
    app.include_router(create_workbench_router(
        features={
            # Knowledge/Memory routers are only mounted when the identity
            # repository-backed principal adapters are available. Do not
            # advertise them as usable in a no-auth composition that omits
            # those adapters; that would turn an intentionally unavailable
            # capability into a misleading UI/API contract.
            "knowledge": identity_repository is not None,
            "rag": rag is not None and identity_repository is not None,
            "rag_query": rag_playground_configured and identity_repository is not None,
            "memory": identity_repository is not None,
            "sessions": sessions_configured,
            "registry": registry_configured,
            "agent_management": registry_configured,
            "tool_connection_test": tool_skill_evaluation_configured,
            "skill_compatibility_evaluation": tool_skill_evaluation_configured,
            "task_execution": task_center_configured,
            "graph": graph_configured,
            "graph_annotation": graph_governance_resolver is not None,
            "graph_visualization": graph_visualization_url is not None,
            "batch_execution": batch_api_configured,
            "approvals": approval_service is not None and approval_authorizer is not None,
            "evaluation_datasets": evaluation_dataset_repository is not None,
            "evaluation_runs": evaluation_run_service is not None,
            "evaluation_reports": evaluation_repository is not None,
            "evaluation_comparisons": evaluation_comparison_service is not None,
            "blackboard": blackboard_configured,
            "quotas": quota_reporting_store is not None or quota_store is not None,
            "finance_ledger": finance_service_resolver is not None,
            "metrics": metrics_exporter is not None,
            "audit": audit_reader is not None and audit_authorizer is not None,
            "prompt_management": prompt_registry is not None and prompt_manage_authorizer is not None,
        },
        resolve_principal=_principal_from_request if task_center_configured else None,
        resolve_task_service=task_service_resolver,
        authorize_task=task_authorizer,
        resolve_agent_routing=resolve_agent_routing,
    ))
    if batch_api_configured:
        app.include_router(create_batch_router(
            resolve_principal=_principal_from_request,
            resolve_service=batch_service_resolver,
            authorize=batch_authorizer or task_authorizer,
        ))
    if blackboard_configured:
        app.include_router(create_blackboard_router(
            resolve_principal=_principal_from_request,
            resolve_repository=blackboard_repository_resolver,
            authorize_scope=blackboard_authorizer,
            verify_evidence_refs=blackboard_evidence_verifier,
            resolve_event_replay=blackboard_event_replay_resolver,
        ))
    if graph_configured:
        graph_identity_context = IdentityContextResolver(identity_repository)
        app.include_router(create_graph_router(
            resolve_principal=_principal_from_request,
            resolve_query_service=graph_query_service_resolver,
            authorize_read=graph_read_authorizer,
            resolve_governance=graph_governance_resolver,
            resolve_knowledge_principal=graph_identity_context.knowledge,
            visualization_url=graph_visualization_url,
        ))
    approvals_configured = any(value is not None for value in (approval_service, approval_authorizer))
    if approvals_configured:
        if approval_service is None or approval_authorizer is None:
            raise ValueError("approval service and approver authorizer must be configured together")
        if approval_risk_resolver is None:
            raise ValueError("approval risk resolver must be configured with the approval service")
        app.include_router(create_approval_router(
            service=approval_service, authorize_approver=approval_authorizer,
            resolve_risk_level=approval_risk_resolver,
            resolve_lifecycle=approval_lifecycle_resolver,
        ))
    if connection_factory is not None:
        app.include_router(create_notifications_router(
            connection_factory=connection_factory,
        ))
    finance_configured = finance_service_resolver is not None
    if finance_configured:
        if finance_authorizer is None:
            raise ValueError("finance service resolver and authorizer must be configured together")
        app.include_router(create_finance_router(
            resolve_service=finance_service_resolver,
            authorize=finance_authorizer,
            approval_service=finance_approval_service,
            verify_approval=finance_approval_verifier,
            audit_writer=finance_audit_writer or resource_audit_writer,
        ))
    ledger_configured = any(value is not None for value in (
        ledger_company_resolver, ledger_cost_resolver, ledger_authorizer,
    ))
    if ledger_configured:
        if (
            ledger_company_resolver is None
            or ledger_cost_resolver is None
            or ledger_authorizer is None
        ):
            raise ValueError(
                "ledger company/cost resolvers and authorizer must be configured together"
            )
        app.include_router(create_ledger_router(
            resolve_principal=_principal_from_request,
            authorize=ledger_authorizer,
            company_ledger_resolver=ledger_company_resolver,
            cost_ledger_resolver=ledger_cost_resolver,
            unified_ledger_resolver=ledger_unified_resolver,
        ))
    audit_configured = any(value is not None for value in (audit_reader, audit_authorizer, run_budget_audit_reader))
    if audit_configured:
        if audit_reader is None or audit_authorizer is None:
            raise ValueError("audit reader and audit authorizer must be configured together")
        app.include_router(create_audit_router(
            reader=audit_reader, identity_reader=identity_audit_reader,
            authorize_read=audit_authorizer,
            budget_reader=run_budget_audit_reader,
        ))
    quota_configured = any(value is not None for value in (
        quota_reporting_store, quota_service, quota_manage_authorizer, quota_scope_authorizer,
    ))
    if quota_configured:
        if quota_reporting_store is None:
            raise ValueError("quota reporting store is required when quota routes are configured")
        app.include_router(create_quota_reporting_router(
            quota_store=quota_reporting_store, quota_service=quota_service,
            authorize_manage=quota_manage_authorizer,
            authorize_scope=quota_scope_authorizer,
            audit_writer=quota_audit_writer or resource_audit_writer,
            quota_policy_service=quota_policy_service,
            authorize_default_policy=quota_default_policy_authorizer,
            authorize_policy_scope=quota_policy_scope_authorizer,
        ))
        if quota_service is not None and quota_manage_authorizer is not None:
            app.include_router(create_quota_admin_router(
                service=quota_service, authorize_manage=quota_manage_authorizer,
                authorize_scope=quota_scope_authorizer,
                audit_writer=quota_audit_writer or resource_audit_writer,
            ))
    elif quota_store is not None:
        app.include_router(create_quota_reporting_router(quota_store=quota_store))
    webhooks_configured = any(value is not None for value in (webhook_admin_service, webhook_admin_authorizer))
    if webhooks_configured:
        if webhook_admin_service is None or webhook_admin_authorizer is None:
            raise ValueError("webhook admin service and authorizer must be configured together")
        app.include_router(create_webhook_admin_router(
            service=webhook_admin_service,
            authorize_manage=webhook_admin_authorizer,
            audit_writer=resource_audit_writer,
        ))
    webhook_delivery_admin_configured = any(value is not None for value in (
        webhook_delivery_store, webhook_delivery_authorizer,
    ))
    if webhook_delivery_replay_service is not None and not webhook_delivery_admin_configured:
        raise ValueError("webhook replay service requires the delivery admin router")
    if webhook_delivery_admin_configured:
        if webhook_delivery_store is None or webhook_delivery_authorizer is None:
            raise ValueError("webhook delivery store and authorizer must be configured together")
        app.include_router(create_webhook_delivery_admin_router(
            store=webhook_delivery_store,
            authorize_manage=webhook_delivery_authorizer,
            replay_service=webhook_delivery_replay_service,
        ))
    if webhook_delivery_worker is not None:
        if not callable(getattr(webhook_delivery_worker, "start", None)) or not callable(
            getattr(webhook_delivery_worker, "stop", None)
        ):
            raise ValueError("webhook_delivery_worker must expose async start() and stop()")
        app.router.on_startup.append(webhook_delivery_worker.start)
        app.router.on_shutdown.append(webhook_delivery_worker.stop)
    if memory_extraction_event_worker is not None:
        if not callable(getattr(memory_extraction_event_worker, "start", None)) or not callable(
            getattr(memory_extraction_event_worker, "stop", None)
        ):
            raise ValueError("memory_extraction_event_worker must expose async start() and stop()")
        app.router.on_startup.append(memory_extraction_event_worker.start)
        app.router.on_shutdown.append(memory_extraction_event_worker.stop)
    if outbox_relay_worker is not None:
        if not callable(getattr(outbox_relay_worker, "start", None)) or not callable(
            getattr(outbox_relay_worker, "stop", None)
        ):
            raise ValueError("outbox_relay_worker must expose async start() and stop()")
        app.router.on_startup.append(outbox_relay_worker.start)
        app.router.on_shutdown.append(outbox_relay_worker.stop)
    connectors_configured = any(value is not None for value in (connector_service_resolver, connector_authorizer))
    if any(worker is not None for worker in (connector_sync_worker, connector_cleanup_worker)) and not connectors_configured:
        raise ValueError("connector workers require connector routes to be configured")
    if connectors_configured:
        if connector_service_resolver is None or connector_authorizer is None:
            raise ValueError("connector service resolver and authorizer must be configured together")
        app.include_router(create_connectors_router(
            resolve_principal=_principal_from_request,
            resolve_service=connector_service_resolver,
            authorize=connector_authorizer,
            audit_writer=resource_audit_writer,
        ))
    for worker, name in (
        (connector_sync_worker, "connector_sync_worker"),
        (connector_cleanup_worker, "connector_cleanup_worker"),
    ):
        if worker is not None:
            if not callable(getattr(worker, "start", None)) or not callable(
                getattr(worker, "stop", None)
            ):
                raise ValueError(f"{name} must expose async start() and stop()")
            app.router.on_startup.append(worker.start)
            app.router.on_shutdown.append(worker.stop)
    runs_configured = any(value is not None for value in (
        run_lifecycle_resolver, run_authorizer, tool_effect_reconciliation_resolver,
        run_budget_ledger_resolver,
    ))
    if runs_configured:
        if run_lifecycle_resolver is None or run_authorizer is None:
            raise ValueError("Run lifecycle resolver and authorizer must be configured together")
        app.include_router(create_runs_router(
            resolve_principal=_principal_from_request,
            resolve_lifecycle=run_lifecycle_resolver,
            authorize=run_authorizer,
            resolve_interventions=run_intervention_resolver,
            resolve_details=run_detail_resolver,
            resolve_budget_ledger=run_budget_ledger_resolver,
            resolve_executor=run_executor_resolver,
            resolve_pause=run_pause_executor_resolver,
            resolve_tool_effects=tool_effect_reconciliation_resolver,
        ))
    if run_replay_resolver is not None:
        if run_authorizer is None:
            raise ValueError("Run replay resolver requires the Run authorizer")
        app.include_router(create_run_replay_router(
            resolve_principal=_principal_from_request,
            resolve_replay=run_replay_resolver,
            authorize=run_authorizer,
        ))
    locale_configured = any(value is not None for value in (
        locale_preference_service, locale_manage_authorizer,
    ))
    if locale_configured:
        if any(value is None for value in (
            locale_preference_service, locale_manage_authorizer, resource_audit_writer,
        )):
            raise ValueError(
                "locale preference service, authorizer and audit writer must be configured together"
            )
        app.include_router(create_locale_preferences_router(
            service=locale_preference_service,
            authorize_manage=locale_manage_authorizer,
            audit_writer=resource_audit_writer,
        ))
    return app
