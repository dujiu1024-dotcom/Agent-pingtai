"""B2-02 规则路由与默认 Agent（架构签字版 v1.1）。

路由顺序固定为四级，任何一级命中即停止：

1. 显式指定：调用方直接给出 ``agent_id``；
2. 租户规则表：``priority`` 升序求值，同优先级按 ``rule_id`` 字典序；
3. 租户默认 Agent：租户配置的兜底；
4. 平台兜底 Agent：平台级单行配置，部署必配。

本模块不做 LLM 语义路由、加权打分或按负载挑 Agent。规则未命中时回退并
标注 ``reason`` / ``fallback_used``，调用方不得把“未命中”映射成 422。
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

ROUTING_REASONS = ("explicit", "rule", "tenant_default", "platform_fallback")
FALLBACK_REASONS = frozenset({"tenant_default", "platform_fallback"})
MATCH_TYPES = ("keyword", "prefix", "regex")

MAX_KEYWORD_WORDS = 20
MAX_KEYWORD_CHARS = 32
MAX_PREFIX_CHARS = 64
MAX_REGEX_CHARS = 200

# 任务输入里常见的“要做什么”字段，按优先级取第一个非空字符串作为路由文本。
PROMPT_KEYS = (
    "prompt", "task", "title", "query", "message",
    "instruction", "content", "text",
)

ConnectionFactory = Callable[[], Any]


class AgentRoutingError(RuntimeError):
    """路由配置或存储不可用。"""


class AgentRoutingUnavailable(AgentRoutingError):
    """四级路由都没有可用的 Agent，或命中目标已不可用。"""


class RoutingRuleInvalid(ValueError):
    """规则本身不满足确定性匹配约束。"""


@dataclass(frozen=True)
class RoutingRule:
    rule_id: str
    target_agent_id: str
    pattern: str
    match_type: str = "keyword"
    priority: int = 100


@dataclass(frozen=True)
class RoutingDecision:
    agent_id: str
    reason: str
    rule_id: str | None = None
    matched_pattern: str | None = None

    @property
    def fallback_used(self) -> bool:
        return self.reason in FALLBACK_REASONS

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "reason": self.reason,
            "fallback_used": self.fallback_used,
            "rule_id": self.rule_id,
            "matched_pattern": self.matched_pattern,
        }


def routing_text(task_input: Mapping[str, Any] | None) -> str:
    """从任务输入中提取用于规则匹配的文本。

    只读取字符串字段，不把整个 JSON 拼进来，避免规则误命中键名。
    """
    if not isinstance(task_input, Mapping):
        return ""
    for key in PROMPT_KEYS:
        value = task_input.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    # 没有约定字段时，按字段名稳定排序拼接全部字符串值。
    parts = [
        value.strip()
        for _key, value in sorted(task_input.items(), key=lambda item: str(item[0]))
        if isinstance(value, str) and value.strip()
    ]
    return "\n".join(parts)


def validate_rule(rule: RoutingRule) -> None:
    """校验规则形态；保存时应把 ``RoutingRuleInvalid`` 映射为 422。"""
    if rule.match_type not in MATCH_TYPES:
        raise RoutingRuleInvalid(f"unsupported match_type: {rule.match_type}")
    pattern = (rule.pattern or "").strip()
    if not pattern:
        raise RoutingRuleInvalid("pattern must be non-empty")
    if rule.match_type == "prefix":
        if len(pattern) > MAX_PREFIX_CHARS:
            raise RoutingRuleInvalid(f"prefix must be at most {MAX_PREFIX_CHARS} characters")
        return
    if rule.match_type == "keyword":
        words = _keyword_words(pattern)
        if not 1 <= len(words) <= MAX_KEYWORD_WORDS:
            raise RoutingRuleInvalid(
                f"keyword must contain 1 to {MAX_KEYWORD_WORDS} words"
            )
        if any(len(word) > MAX_KEYWORD_CHARS for word in words):
            raise RoutingRuleInvalid(
                f"each keyword must be at most {MAX_KEYWORD_CHARS} characters"
            )
        return
    if len(pattern) > MAX_REGEX_CHARS:
        raise RoutingRuleInvalid(f"regex must be at most {MAX_REGEX_CHARS} characters")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise RoutingRuleInvalid(f"invalid regex: {exc}") from exc


def _keyword_words(pattern: str) -> list[str]:
    return [word for word in re.split(r"[,，\s]+", pattern.strip()) if word]


def rule_matches(rule: RoutingRule, text: str) -> bool:
    """确定性匹配：keyword 任一命中、prefix 前缀、regex 部分匹配。"""
    pattern = (rule.pattern or "").strip()
    if not pattern or not text or not text.strip():
        return False
    haystack = text.casefold()
    if rule.match_type == "prefix":
        return haystack.startswith(pattern.casefold())
    if rule.match_type == "regex":
        try:
            return re.search(pattern, text, re.IGNORECASE) is not None
        except re.error:
            return False
    # keyword：中文按字面，大小写归一；多个词之间是“或”。
    return any(word.casefold() in haystack for word in _keyword_words(pattern))


def select_rule(rules: Sequence[RoutingRule], text: str) -> RoutingRule | None:
    """按 ``priority`` 升序取第一条命中的规则。

    使用确定性排序：``priority`` 升序，同优先级按 ``rule_id`` 字典序，
    保证同一输入在同一规则集下结果一致。
    """
    for rule in sorted(rules, key=lambda item: (item.priority, item.rule_id)):
        if rule_matches(rule, text):
            return rule
    return None


def resolve_decision(
    *,
    explicit_agent_id: str | None,
    rules: Sequence[RoutingRule],
    text: str,
    tenant_default_agent_id: str | None,
    platform_default_agent_id: str | None,
) -> RoutingDecision:
    """执行四级确定性路由并返回带标注的决策。"""
    explicit = (explicit_agent_id or "").strip()
    if explicit:
        return RoutingDecision(agent_id=explicit, reason="explicit")

    rule = select_rule(rules, text)
    if rule is not None:
        return RoutingDecision(
            agent_id=rule.target_agent_id, reason="rule",
            rule_id=rule.rule_id, matched_pattern=rule.pattern,
        )

    tenant_default = (tenant_default_agent_id or "").strip()
    if tenant_default:
        return RoutingDecision(agent_id=tenant_default, reason="tenant_default")

    platform_default = (platform_default_agent_id or "").strip()
    if platform_default:
        return RoutingDecision(agent_id=platform_default, reason="platform_fallback")

    raise AgentRoutingUnavailable(
        "platform_agent_routing_platform_default is not configured; "
        "platform fallback is a deployment prerequisite"
    )


def _row_value(row: Any, key: str) -> Any:
    if isinstance(row, Mapping):
        return row.get(key)
    try:
        return row[key]
    except (KeyError, TypeError, IndexError):
        return None


async def load_platform_default_agent(
    connection_factory: ConnectionFactory,
) -> str | None:
    """读取平台兜底 Agent；未配置时返回 None。"""
    connection = await connection_factory()
    async with connection:
        cursor = await connection.execute(
            "SELECT default_agent_id FROM platform_agent_routing_platform_default "
            "WHERE singleton_id=1"
        )
        row = await cursor.fetchone()
    value = _row_value(row, "default_agent_id") if row is not None else None
    return str(value).strip() if value else None


async def platform_default_is_active(
    connection_factory: ConnectionFactory, agent_id: str,
) -> bool:
    """启动校验：平台兜底 Agent 必须存在且 active/已发布。"""
    value = (agent_id or "").strip()
    if not value:
        return False
    connection = await connection_factory()
    async with connection:
        cursor = await connection.execute(
            """SELECT 1 FROM platform_agents
               WHERE agent_id=%s AND status='active'
               UNION ALL
               SELECT 1 FROM platform_registry_active
               WHERE kind='agent' AND item_id=%s
               LIMIT 1""",
            (value, value),
        )
        return await cursor.fetchone() is not None


async def set_platform_default_agent(
    connection_factory: ConnectionFactory, agent_id: str,
) -> None:
    """幂等写入平台兜底 Agent；已存在时不覆盖运维配置。"""
    value = (agent_id or "").strip()
    if not value:
        raise ValueError("platform default agent_id must be non-empty")
    connection = await connection_factory()
    async with connection:
        await connection.execute(
            """INSERT INTO platform_agent_routing_platform_default
               (singleton_id, default_agent_id) VALUES (1, %s)
               ON CONFLICT (singleton_id) DO NOTHING""",
            (value,),
        )


class PostgresAgentRoutingRepository:
    """读取租户路由配置的 PostgreSQL 适配器。"""

    def __init__(self, *, tenant_id: str, connection_factory: ConnectionFactory) -> None:
        if not tenant_id.strip():
            raise ValueError("tenant_id is required")
        self.tenant_id = tenant_id
        self._connect = connection_factory

    async def list_rules(self) -> list[RoutingRule]:
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                """SELECT rule_id, target_agent_id, pattern, match_type, priority
                   FROM platform_agent_routing_rules
                   WHERE tenant_id=%s AND enabled
                   ORDER BY priority ASC, rule_id ASC""",
                (self.tenant_id,),
            )
            rows = await cursor.fetchall()
        return [
            RoutingRule(
                rule_id=str(_row_value(row, "rule_id")),
                target_agent_id=str(_row_value(row, "target_agent_id")),
                pattern=str(_row_value(row, "pattern")),
                match_type=str(_row_value(row, "match_type") or "keyword"),
                priority=int(_row_value(row, "priority") or 100),
            )
            for row in rows
        ]

    async def get_tenant_default(self) -> str | None:
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                "SELECT default_agent_id FROM platform_agent_routing_defaults "
                "WHERE tenant_id=%s",
                (self.tenant_id,),
            )
            row = await cursor.fetchone()
        value = _row_value(row, "default_agent_id") if row is not None else None
        return str(value).strip() if value else None

    async def get_platform_default(self) -> str | None:
        return await load_platform_default_agent(self._connect)

    async def agent_is_active(self, agent_id: str) -> bool:
        value = (agent_id or "").strip()
        if not value:
            return False
        connection = await self._connect()
        async with connection:
            cursor = await connection.execute(
                """SELECT 1 FROM platform_agents
                   WHERE tenant_id=%s AND agent_id=%s AND status='active'
                   UNION ALL
                   SELECT 1 FROM platform_registry_active
                   WHERE tenant_id=%s AND kind='agent' AND item_id=%s
                   LIMIT 1""",
                (self.tenant_id, value, self.tenant_id, value),
            )
            return await cursor.fetchone() is not None


class AgentRoutingService:
    """面向调用方的路由服务；显式指定时不访问数据库。"""

    def __init__(self, repository: PostgresAgentRoutingRepository) -> None:
        self.repository = repository

    async def route(
        self, *, text: str, explicit_agent_id: str | None = None,
    ) -> RoutingDecision:
        explicit = (explicit_agent_id or "").strip()
        if explicit:
            return RoutingDecision(agent_id=explicit, reason="explicit")
        rules = await self.repository.list_rules()
        tenant_default = await self.repository.get_tenant_default()
        platform_default = await self.repository.get_platform_default()
        decision = resolve_decision(
            explicit_agent_id=None,
            rules=rules,
            text=text,
            tenant_default_agent_id=tenant_default,
            platform_default_agent_id=platform_default,
        )
        # 运行时再校验一次：悬空/停用的目标返回可解释的 409，而不是创建必败任务。
        if not await self.repository.agent_is_active(decision.agent_id):
            raise AgentRoutingUnavailable(
                f"routed agent is not available: {decision.agent_id}"
            )
        return decision
