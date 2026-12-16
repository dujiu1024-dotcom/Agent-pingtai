from __future__ import annotations

import unittest
from pathlib import Path

from agent_platform.control_plane.agent_routing import (
    AgentRoutingService,
    AgentRoutingUnavailable,
    RoutingRule,
    RoutingRuleInvalid,
    resolve_decision,
    routing_text,
    select_rule,
    validate_rule,
)

MIGRATION = Path("agent_platform/storage/postgres/116_agent_routing.sql")


def _rule(rule_id, agent_id, pattern, *, match_type="keyword", priority=100):
    return RoutingRule(
        rule_id=rule_id, target_agent_id=agent_id, pattern=pattern,
        match_type=match_type, priority=priority,
    )


class RuleSelectionTests(unittest.TestCase):
    def test_lower_priority_number_wins(self):
        rules = [
            _rule("r-late", "assistant", "报销", priority=200),
            _rule("r-early", "finance", "报销", priority=10),
        ]
        self.assertEqual(select_rule(rules, "帮我处理报销").rule_id, "r-early")

    def test_equal_priority_sorted_by_rule_id(self):
        rules = [
            _rule("r-b", "hr", "报销"),
            _rule("r-a", "finance", "报销"),
        ]
        self.assertEqual(select_rule(rules, "报销").rule_id, "r-a")

    def test_keyword_is_case_insensitive_any_word(self):
        rules = [_rule("r1", "ops", "Deploy, 发布")]
        self.assertIsNotNone(select_rule(rules, "please deploy now"))
        self.assertIsNotNone(select_rule(rules, "今晚发布"))
        self.assertIsNone(select_rule(rules, "please release now"))

    def test_prefix_only_matches_start(self):
        rules = [_rule("r1", "hr", "/hr", match_type="prefix")]
        self.assertIsNotNone(select_rule(rules, "/hr 招聘"))
        self.assertIsNone(select_rule(rules, "请 /hr 招聘"))

    def test_regex_is_partial_match(self):
        rules = [_rule("r1", "ops", r"^告警[:：]", match_type="regex")]
        self.assertIsNotNone(select_rule(rules, "告警：磁盘满"))
        self.assertIsNone(select_rule(rules, "磁盘告警：满了"))

    def test_empty_text_never_matches(self):
        self.assertIsNone(select_rule([_rule("r1", "hr", "招聘")], "  "))


class RuleValidationTests(unittest.TestCase):
    def test_keyword_word_limits(self):
        with self.assertRaises(RoutingRuleInvalid):
            validate_rule(_rule("r1", "hr", "a" * 33))
        words = ",".join(f"w{i}" for i in range(21))
        with self.assertRaises(RoutingRuleInvalid):
            validate_rule(_rule("r1", "hr", words))

    def test_invalid_regex_rejected(self):
        with self.assertRaises(RoutingRuleInvalid):
            validate_rule(_rule("r1", "hr", "([", match_type="regex"))


class RoutingDecisionTests(unittest.TestCase):
    def test_explicit_wins_over_every_other_level(self):
        decision = resolve_decision(
            explicit_agent_id="ops",
            rules=[_rule("r1", "finance", "报销")],
            text="报销",
            tenant_default_agent_id="assistant",
            platform_default_agent_id="local-assistant",
        )
        self.assertEqual((decision.agent_id, decision.reason), ("ops", "explicit"))
        self.assertFalse(decision.fallback_used)

    def test_rule_wins_over_defaults_and_records_rule(self):
        decision = resolve_decision(
            explicit_agent_id=None,
            rules=[_rule("r1", "finance", "报销")],
            text="帮我报销差旅",
            tenant_default_agent_id="assistant",
            platform_default_agent_id="local-assistant",
        )
        self.assertEqual((decision.agent_id, decision.reason), ("finance", "rule"))
        self.assertEqual(decision.rule_id, "r1")
        self.assertEqual(decision.matched_pattern, "报销")
        self.assertFalse(decision.fallback_used)

    def test_tenant_default_marks_fallback(self):
        decision = resolve_decision(
            explicit_agent_id=None, rules=[], text="随便做点什么",
            tenant_default_agent_id="assistant",
            platform_default_agent_id="local-assistant",
        )
        self.assertEqual((decision.reason, decision.agent_id), ("tenant_default", "assistant"))
        self.assertTrue(decision.fallback_used)

    def test_platform_default_marks_fallback(self):
        decision = resolve_decision(
            explicit_agent_id=None, rules=[], text="随便做点什么",
            tenant_default_agent_id=None,
            platform_default_agent_id="local-assistant",
        )
        self.assertEqual(
            (decision.reason, decision.agent_id), ("platform_fallback", "local-assistant"),
        )
        self.assertTrue(decision.fallback_used)
        self.assertEqual(decision.as_dict()["fallback_used"], True)

    def test_no_target_is_unavailable_not_422(self):
        with self.assertRaises(AgentRoutingUnavailable):
            resolve_decision(
                explicit_agent_id=None, rules=[], text="x",
                tenant_default_agent_id=None, platform_default_agent_id=None,
            )


class _Repo:
    def __init__(self, rules=(), tenant=None, platform=None, active=True):
        self.rules = list(rules)
        self.tenant = tenant
        self.platform = platform
        self.active = active
        self.calls = 0

    async def list_rules(self):
        self.calls += 1
        return self.rules

    async def get_tenant_default(self):
        self.calls += 1
        return self.tenant

    async def get_platform_default(self):
        self.calls += 1
        return self.platform

    async def agent_is_active(self, _agent_id):
        return self.active


class RoutingServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_short_circuits_without_repository(self):
        repo = _Repo(platform="local-assistant")
        decision = await AgentRoutingService(repo).route(
            text="报销", explicit_agent_id="finance",
        )
        self.assertEqual(decision.reason, "explicit")
        self.assertEqual(repo.calls, 0)

    async def test_miss_falls_back_to_platform(self):
        repo = _Repo(platform="local-assistant")
        decision = await AgentRoutingService(repo).route(text="没有规则命中")
        self.assertEqual(decision.reason, "platform_fallback")
        self.assertTrue(decision.fallback_used)

    async def test_inactive_target_is_unavailable(self):
        repo = _Repo(platform="local-assistant", active=False)
        with self.assertRaises(AgentRoutingUnavailable):
            await AgentRoutingService(repo).route(text="没有规则命中")


class RoutingTextTests(unittest.TestCase):
    def test_prefers_prompt_field(self):
        self.assertEqual(
            routing_text({"message": "m", "prompt": "p", "title": "t"}), "p",
        )

    def test_falls_back_to_sorted_string_values(self):
        self.assertEqual(routing_text({"b": "2", "a": "1"}), "1\n2")

    def test_ignores_non_string_values(self):
        self.assertEqual(routing_text({"a": 1, "b": {"x": "y"}}), "")


class RoutingMigrationTests(unittest.TestCase):
    def test_migration_creates_four_level_schema(self):
        sql = MIGRATION.read_text(encoding="utf-8")
        self.assertIn("platform_agent_routing_rules", sql)
        self.assertIn("platform_agent_routing_defaults", sql)
        self.assertIn("platform_agent_routing_platform_default", sql)
        self.assertIn("singleton_id", sql)
        self.assertIn("target_agent_id", sql)
        self.assertIn("routing_reason", sql)
        self.assertIn("platform_fallback", sql)


if __name__ == "__main__":
    unittest.main()
