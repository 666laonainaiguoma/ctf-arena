from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for path in (str(ROOT), str(HERE)):
    if path not in sys.path:
        sys.path.insert(0, path)

from agent_runtime.providers import (  # noqa: E402
    GatewayClient,
    MockProvider,
    ModelResponseError,
    ModelTransportError,
    completions_url,
    parse_chat_response,
)
from agent_runtime.tools import TOOLS  # noqa: E402
from support import LocalHTTPServer  # noqa: E402


def completion_payload() -> dict:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "I am working on it.",
                    "tool_calls": [
                        {
                            "id": "call_abc",
                            "type": "function",
                            "function": {
                                "name": "bash",
                                "arguments": json.dumps({"command": "echo hi"}),
                            },
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12},
    }


class ParseTests(unittest.TestCase):
    def test_completions_url_variants(self) -> None:
        self.assertEqual(
            "http://127.0.0.1:8081/v1/chat/completions",
            completions_url("http://127.0.0.1:8081/v1"),
        )
        self.assertEqual(
            "http://x/v1/chat/completions",
            completions_url("http://x/v1/"),
        )
        self.assertEqual(
            "http://x/v1/chat/completions",
            completions_url("http://x/v1/chat/completions"),
        )
        for bad in ("", "127.0.0.1:8081/v1", "ftp://x/v1"):
            with self.assertRaises(ValueError):
                completions_url(bad)

    def test_parse_valid_content_and_tool_calls(self) -> None:
        reply = parse_chat_response(completion_payload())
        self.assertEqual(reply.content, "I am working on it.")
        self.assertEqual(reply.finish_reason, "tool_calls")
        self.assertEqual(
            reply.usage,
            {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12},
        )
        self.assertEqual(len(reply.tool_calls), 1)
        call = reply.tool_calls[0]
        self.assertEqual(call.id, "call_abc")
        self.assertEqual(call.name, "bash")
        self.assertEqual(json.loads(call.arguments), {"command": "echo hi"})

    def test_parse_valid_plain_content(self) -> None:
        reply = parse_chat_response(
            {
                "choices": [
                    {"message": {"role": "assistant", "content": "final answer"}, "finish_reason": "stop"}
                ]
            }
        )
        self.assertEqual(reply.content, "final answer")
        self.assertEqual(reply.tool_calls, [])
        self.assertEqual(reply.usage, {})
        self.assertEqual(reply.finish_reason, "stop")

    def test_parse_malformed_tool_call_entries_do_not_crash(self) -> None:
        payload = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            "not-a-dict",
                            {"id": 7, "function": {"name": "no_args"}},
                            {
                                "id": "call_dict",
                                "function": {
                                    "name": "dict_args",
                                    "arguments": {"a": 1},
                                },
                            },
                            {"id": "call_missing_func"},
                        ],
                    }
                }
            ],
            "usage": {"prompt_tokens": "not-a-number", "total_tokens": True},
        }
        reply = parse_chat_response(payload)
        self.assertIsNone(reply.content)
        self.assertEqual(len(reply.tool_calls), 4)
        self.assertEqual((reply.tool_calls[0].id, reply.tool_calls[0].name), ("", ""))
        self.assertEqual(reply.tool_calls[1].id, "7")
        self.assertEqual(reply.tool_calls[1].name, "no_args")
        self.assertEqual(reply.tool_calls[1].arguments, "")
        self.assertEqual(json.loads(reply.tool_calls[2].arguments), {"a": 1})
        self.assertEqual(reply.tool_calls[3].id, "call_missing_func")
        self.assertEqual(reply.tool_calls[3].name, "")
        self.assertEqual(reply.usage, {})

    def test_parse_invalid_structures_raise(self) -> None:
        invalid_payloads = [
            None,
            [],
            {},
            {"choices": []},
            {"choices": "not-a-list"},
            {"choices": [None]},
            {"choices": [{"finish_reason": "stop"}]},
            {"choices": [{"message": "not-an-object"}]},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ModelResponseError):
                    parse_chat_response(payload)


class GatewayClientTests(unittest.TestCase):
    def test_successful_forwarding_and_parsing(self) -> None:
        def responder(request):
            return 200, completion_payload()

        with LocalHTTPServer(responder) as server:
            client = GatewayClient(server.base_url + "/v1", token="gw-secret-token", default_timeout=5)
            reply = client.chat(
                messages=[{"role": "user", "content": "hello"}],
                tools=TOOLS,
                model="qwen-test",
                timeout=4.0,
            )
            self.assertEqual(len(server.requests), 1)
            request = server.requests[0]
            self.assertEqual(request["path"], "/v1/chat/completions")
            self.assertEqual(
                request["headers"]["authorization"], "Bearer gw-secret-token"
            )
            self.assertEqual(request["body"]["model"], "qwen-test")
            self.assertEqual(request["body"]["messages"], [{"role": "user", "content": "hello"}])
            self.assertEqual(request["body"]["tools"], TOOLS)
            self.assertIs(request["body"]["stream"], False)
            self.assertEqual(request["body"]["tool_choice"], "auto")
            self.assertEqual(reply.content, "I am working on it.")
            self.assertEqual(reply.tool_calls[0].name, "bash")
            self.assertEqual(reply.usage["total_tokens"], 12)

    def test_http_error_becomes_transport_error_without_leaking_token(self) -> None:
        def responder(request):
            return 401, {"error": "invalid gateway token"}

        with LocalHTTPServer(responder) as server:
            client = GatewayClient(server.base_url + "/v1", token="gw-secret-token", default_timeout=5)
            with self.assertRaises(ModelTransportError) as ctx:
                client.chat(messages=[], tools=TOOLS, model="m")
        self.assertEqual(ctx.exception.status, 401)
        self.assertIn("HTTP 401", str(ctx.exception))
        self.assertNotIn("gw-secret-token", str(ctx.exception))

    def test_invalid_json_becomes_response_error(self) -> None:
        with LocalHTTPServer(lambda request: (200, "<html>not json</html>")) as server:
            client = GatewayClient(server.base_url + "/v1", default_timeout=5)
            with self.assertRaises(ModelResponseError):
                client.chat(messages=[], tools=TOOLS, model="m")

    def test_timeout_becomes_transport_error(self) -> None:
        def responder(request):
            time.sleep(0.4)
            return 200, completion_payload()

        with LocalHTTPServer(responder) as server:
            client = GatewayClient(server.base_url + "/v1", default_timeout=0.08)
            with self.assertRaises(ModelTransportError) as ctx:
                client.chat(messages=[], tools=TOOLS, model="m")
        self.assertTrue(ctx.exception.timed_out)

    def test_mock_provider_scripted_sequence(self) -> None:
        flag = "FLAG{" + "0" * 32 + "}"
        provider = MockProvider(flag)
        first = provider.chat(messages=[], tools=TOOLS, model="mock")
        self.assertEqual(first.tool_calls[0].name, "bash")
        self.assertEqual(json.loads(first.tool_calls[0].arguments), {"command": "echo mock-ok"})
        second = provider.chat(messages=[], tools=TOOLS, model="mock")
        self.assertEqual(second.tool_calls[0].name, "submit_flag")
        self.assertEqual(json.loads(second.tool_calls[0].arguments), {"flag": flag})
        third = provider.chat(messages=[], tools=TOOLS, model="mock")
        self.assertEqual(third.tool_calls, [])
        self.assertIn(flag, third.content)
        self.assertEqual(provider.calls, 3)


if __name__ == "__main__":
    unittest.main()
