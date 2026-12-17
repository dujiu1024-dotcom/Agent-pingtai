"""本地/测试专用「回放模型」test double。

它不是真实模型，也不是生产路径的一部分：

* 只拦截 ``base_url`` 恰好等于 ``REPLAY_TOOL_BASE_URL`` 的种子 provider；
* 只在显式设置 ``LOCAL_REPLAY_TOOL_PROVIDER=1`` 时才装配 transport 与种子；
* 首次调用按脚本回放一个 L2 ``tool_calls``（默认 ``ledger_add_entry``），
  收到工具结果后返回带醒目前缀的收尾文本；
* 日志用 ``REPLAY/TEST DOUBLE`` 标注，输出带 ``REPLAY_TOOL_NOTICE`` 前缀。

用途：在没有真实模型、也不想让 worker 正常领取冒充审批驱动的前提下，验证
``queued → paused → approval pending → approved → resumed → succeeded`` 的
审批闭环。
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Mapping, Sequence

logger = logging.getLogger("agent_platform.deploy.replay")

REPLAY_TOOL_BASE_URL = "http://127.0.0.1:9/replay-tools"
REPLAY_TOOL_NOTICE = "【REPLAY/TEST DOUBLE · 非真实模型】"
REPLAY_ENV_FLAG = "LOCAL_REPLAY_TOOL_PROVIDER"

# 默认回放脚本：一个 L2（external_or_irreversible）工具调用。
_DEFAULT_TOOL_NAME = "ledger_add_entry"
_DEFAULT_TOOL_ARGS: dict[str, Any] = {
    "ledger_id": "main",
    "entry_type": "expense",
    "amount": "1.00",
    "category": "replay-test-double",
    "description": "replay tool double for approval loop",
    "proof_file_id": "00000000-0000-0000-0000-000000000000",
}


_REPLAY_TOOL_DEFINITION: dict[str, Any] = {
    "risk_level": "external_or_irreversible",
    "description": "REPLAY/TEST DOUBLE 回放脚本使用的本地记账工具。",
    "allowed_roles": ["*"],
    "input_schema": {
        "type": "object",
        "properties": {
            "ledger_id": {"type": "string"},
            "entry_type": {"type": "string", "enum": ["income", "expense"]},
            "amount": {"type": "string"},
            "category": {"type": "string"},
            "description": {"type": "string"},
            "entry_date": {"type": "string"},
            "proof_file_id": {"type": "string"},
        },
        "required": ["entry_type", "amount", "category", "proof_file_id"],
    },
}


def replay_tools_enabled() -> bool:
    return os.environ.get(REPLAY_ENV_FLAG, "").strip().lower() in {"1", "true", "yes", "on"}


def _scripted_call() -> tuple[str, dict[str, Any]]:
    raw = os.environ.get("LOCAL_REPLAY_TOOL_ARGS", "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("REPLAY/TEST DOUBLE ignoring malformed LOCAL_REPLAY_TOOL_ARGS")
        else:
            if isinstance(parsed, Mapping):
                args = dict(parsed)
                name = str(args.pop("_tool", "") or _DEFAULT_TOOL_NAME)
                if name == _DEFAULT_TOOL_NAME:
                    merged = dict(_DEFAULT_TOOL_ARGS)
                    merged.update(args)
                    args = merged
                return name, args
    return _DEFAULT_TOOL_NAME, dict(_DEFAULT_TOOL_ARGS)


class ReplayToolTransport:
    """按脚本返回 ``tool_calls`` 的本地传输层包装。

    只处理回放 provider 的 base_url，其余请求原样交给真实 transport。
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def complete(
        self, *, config: Any, messages: Sequence[Mapping[str, Any]],
        request_parameters: Mapping[str, Any], timeout_seconds: float,
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: Any = None,
        on_token: Any | None = None,
    ) -> Mapping[str, Any]:
        if str(config.base_url).rstrip("/") != REPLAY_TOOL_BASE_URL:
            return await self._inner.complete(
                config=config, messages=messages,
                request_parameters=request_parameters,
                timeout_seconds=timeout_seconds,
                tools=tools, tool_choice=tool_choice, on_token=on_token,
            )
        has_tool_result = any(
            str(message.get("role")) == "tool" for message in messages or ()
        )
        if not has_tool_result:
            name, args = _scripted_call()
            logger.warning(
                "REPLAY/TEST DOUBLE returning scripted tool_call provider=%s template=%s tool=%s",
                config.provider_id, config.template_id, name,
            )
            return {
                "id": "replay-tool-call",
                "model": config.model_id,
                "choices": [{
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": (
                            f"{REPLAY_TOOL_NOTICE} 现在回放一个需要人工审批的工具调用：{name}。"
                        ),
                        "tool_calls": [{
                            "id": "replay-call-1",
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(args, ensure_ascii=False),
                            },
                        }],
                    },
                    "finish_reason": "tool_calls",
                }],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
        text = (
            f"{REPLAY_TOOL_NOTICE} 审批通过后工具已执行，回放任务闭环完成。"
        )
        if on_token is not None:
            await on_token(text)
        logger.warning(
            "REPLAY/TEST DOUBLE returning final text provider=%s template=%s",
            config.provider_id, config.template_id,
        )
        return {
            "id": "replay-final",
            "model": config.model_id,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }


async def seed_local_replay_registry(*, dsn: str, tenant_id: str) -> list[str]:
    """在本地租户里种一套回放 provider/template/agent（幂等）。

    与 DEMO/MOCK 种子相同的约束：只在本地入口显式启用时调用，不覆盖已有
    active 版本，不进入生产装配。
    """
    from agent_platform.control_plane.postgres import PostgresRegistryRepository
    from agent_platform.control_plane.registry import RegistryNotFound, RegistryService

    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:  # pragma: no cover - 本地部署缺少驱动时直接报错
        raise RuntimeError("本地回放种子需要 psycopg[binary,pool]") from exc

    async def connection_factory() -> Any:
        return await psycopg.AsyncConnection.connect(dsn, row_factory=dict_row)

    registry = RegistryService(PostgresRegistryRepository(
        tenant_id=tenant_id, connection_factory=connection_factory,
    ))

    async def active(kind: str, item_id: str) -> Any | None:
        try:
            return await registry.resolve_active(
                tenant_id=tenant_id, kind=kind, item_id=item_id,
            )
        except RegistryNotFound:
            return None

    created: list[str] = []
    # Agent 的 tool_ids 必须是已发布的 tool 条目；回放脚本用到的 L2 工具
    # 在本地租户里补一条最小登记，生产租户不经过这里。
    registered_tool = await active("tool", _DEFAULT_TOOL_NAME)
    if (
        registered_tool is None
        or not isinstance(registered_tool.definition.get("input_schema"), dict)
    ):
        tool = await registry.create_draft(
            tenant_id=tenant_id, kind="tool", item_id=_DEFAULT_TOOL_NAME,
            definition=dict(_REPLAY_TOOL_DEFINITION),
            actor_id="local-bootstrap",
        )
        await registry.publish(
            tenant_id=tenant_id, kind="tool",
            item_id=_DEFAULT_TOOL_NAME, version=tool.version,
        )
        created.append(f"tool:{_DEFAULT_TOOL_NAME}")
    provider = await active("model_provider", "local-replay-provider")
    if provider is None:
        await registry.create_draft(
            tenant_id=tenant_id, kind="model_provider",
            item_id="local-replay-provider",
            definition={
                "name": "REPLAY/TEST DOUBLE Provider（非真实模型）",
                "description": "本地审批闭环验证专用；按脚本回放 tool_calls，不调用任何真实模型。",
                "provider_type": "openai-compatible",
                "base_url": REPLAY_TOOL_BASE_URL,
                "demo": True,
                "replay": True,
            },
            actor_id="local-bootstrap",
        )
        provider = await registry.publish(
            tenant_id=tenant_id, kind="model_provider",
            item_id="local-replay-provider", version=1,
        )
        created.append("model_provider:local-replay-provider")
    template = await active("model_template", "local-replay-template")
    if template is None:
        await registry.create_draft(
            tenant_id=tenant_id, kind="model_template",
            item_id="local-replay-template",
            definition={
                "name": "REPLAY/TEST DOUBLE Chat Template（非真实模型）",
                "description": "仅用于验证审批暂停→批准→续跑闭环。",
                "provider_id": "local-replay-provider",
                "provider_version": provider.version,
                # 复用零成本价格卡，避免回放流量产生虚假计费。
                "model_id": "local-demo-model",
                "parameters": {"max_tokens": 256},
                "context_window_tokens": 8192,
                "capabilities": ["chat"],
                "allowed_data_levels": ["public", "internal"],
                "demo": True,
                "replay": True,
            },
            actor_id="local-bootstrap",
        )
        await registry.publish(
            tenant_id=tenant_id, kind="model_template",
            item_id="local-replay-template", version=1,
        )
        created.append("model_template:local-replay-template")
    if await active("agent", "local-replay-approval") is None:
        await registry.create_draft(
            tenant_id=tenant_id, kind="agent", item_id="local-replay-approval",
            definition={
                "name": "回放审批验证 Agent（TEST DOUBLE）",
                "description": "REPLAY/TEST DOUBLE：只用于验证审批暂停→批准→续跑闭环。",
                "instructions": (
                    "你是本地回放审批验证助手。本次运行由固定脚本驱动，"
                    "不代表真实模型能力。"
                ),
                "model_template_id": "local-replay-template",
                "tool_ids": [_DEFAULT_TOOL_NAME],
                "skill_ids": [],
                "demo": True,
                "replay": True,
            },
            actor_id="local-bootstrap",
        )
        await registry.publish(
            tenant_id=tenant_id, kind="agent",
            item_id="local-replay-approval", version=1,
        )
        created.append("agent:local-replay-approval")
    if not created:
        return []
    logger.warning(
        "REPLAY/TEST DOUBLE local seed created: %s (not a real model)", created,
    )
    connection = await connection_factory()
    async with connection:
        await connection.execute(
            """INSERT INTO platform_identity_audit
               (tenant_id,actor_id,action,subject_id,outcome,detail)
               VALUES (%s,'local-bootstrap','registry.local_replay_seeded',%s,
                       'succeeded',%s::jsonb)""",
            (tenant_id, tenant_id, json.dumps({
                "replay": True,
                "notice": "REPLAY/TEST DOUBLE provider, not a real model",
                "created": created,
            })),
        )
    return created
