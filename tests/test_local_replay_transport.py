"""本地回放模型 test double 的行为测试（纯标准库 + 轻量导入）。"""
from __future__ import annotations

import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from deploy.local_replay import (
    REPLAY_TOOL_BASE_URL,
    REPLAY_TOOL_NOTICE,
    ReplayToolTransport,
    replay_tools_enabled,
)


class _Inner:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def complete(self, **kwargs):
        self.calls.append(kwargs)
        return {"choices": [{"message": {"role": "assistant", "content": "real"}}]}


def _config(base_url: str) -> SimpleNamespace:
    return SimpleNamespace(base_url=base_url, provider_id="p", template_id="t", model_id="m")


class ReplayToolTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_replays_one_tool_call_then_final_text_for_marked_provider(self):
        inner = _Inner()
        transport = ReplayToolTransport(inner)
        first = await transport.complete(
            config=_config(REPLAY_TOOL_BASE_URL), messages=[{"role": "user", "content": "hi"}],
            request_parameters={}, timeout_seconds=1.0,
        )
        message = first["choices"][0]["message"]
        self.assertEqual(first["choices"][0]["finish_reason"], "tool_calls")
        self.assertIn(REPLAY_TOOL_NOTICE, message["content"])
        call = message["tool_calls"][0]
        self.assertEqual(call["function"]["name"], "ledger_add_entry")
        self.assertIn("amount", json.loads(call["function"]["arguments"]))
        self.assertEqual(inner.calls, [])

        second = await transport.complete(
            config=_config(REPLAY_TOOL_BASE_URL),
            messages=[
                {"role": "user", "content": "hi"},
                {"role": "tool", "tool_call_id": "replay-call-1", "content": "{}"},
            ],
            request_parameters={}, timeout_seconds=1.0,
        )
        self.assertEqual(second["choices"][0]["finish_reason"], "stop")
        self.assertIn(REPLAY_TOOL_NOTICE, second["choices"][0]["message"]["content"])
        self.assertEqual(inner.calls, [])

    async def test_non_replay_provider_passes_through(self):
        inner = _Inner()
        transport = ReplayToolTransport(inner)
        result = await transport.complete(
            config=_config("https://api.example.test/v1"),
            messages=[{"role": "user", "content": "hi"}], request_parameters={},
            timeout_seconds=1.0,
        )
        self.assertEqual(result["choices"][0]["message"]["content"], "real")
        self.assertEqual(len(inner.calls), 1)

    def test_replay_provider_is_off_unless_explicitly_enabled(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(replay_tools_enabled())
        with mock.patch.dict(os.environ, {"LOCAL_REPLAY_TOOL_PROVIDER": "1"}):
            self.assertTrue(replay_tools_enabled())

    async def test_scripted_arguments_can_be_overridden_for_local_fixtures(self):
        inner = _Inner()
        transport = ReplayToolTransport(inner)
        override = json.dumps({"amount": "9.99", "category": "演示"})
        with mock.patch.dict(os.environ, {"LOCAL_REPLAY_TOOL_ARGS": override}):
            response = await transport.complete(
                config=_config(REPLAY_TOOL_BASE_URL), messages=[],
                request_parameters={}, timeout_seconds=1.0,
            )
        arguments = json.loads(
            response["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]
        )
        self.assertEqual(arguments["amount"], "9.99")
        self.assertEqual(arguments["category"], "演示")
        self.assertEqual(arguments["ledger_id"], "main")


if __name__ == "__main__":
    unittest.main()
