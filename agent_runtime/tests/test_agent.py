from __future__ import annotations

import copy
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_runtime.agent import Agent  # noqa: E402
from agent_runtime.config import AgentConfig  # noqa: E402
from agent_runtime.providers import (  # noqa: E402
    ModelReply,
    ModelTransportError,
    ToolCall,
)


class FakeProvider:
    def __init__(self, replies: list[Any]):
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def chat(self, messages, tools, model, timeout=None):
        self.calls.append(
            {
                "messages": copy.deepcopy(messages),
                "tools": tools,
                "model": model,
                "timeout": timeout,
            }
        )
        if not self.replies:
            raise AssertionError("unexpected extra model call")
        item = self.replies.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class SlowTimeoutProvider:
    def __init__(self, delay: float):
        self.delay = delay
        self.calls: list[dict[str, Any]] = []

    def chat(self, messages, tools, model, timeout=None):
        self.calls.append({"timeout": timeout, "messages": copy.deepcopy(messages)})
        time.sleep(self.delay)
        raise ModelTransportError("model request timed out", timed_out=True)


class AgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def make_config(self, **overrides: Any) -> AgentConfig:
        values: dict[str, Any] = {
            "task_prompt": "Solve the unit-test challenge.",
            "system_prompt": "You are a test contestant.",
            "workdir": self.root / "work",
            "log_path": self.root / "logs" / "run.jsonl",
            "result_path": self.root / "out" / "result.json",
            "max_steps": 5,
            "max_wall_seconds": 30.0,
            "command_timeout": 5.0,
            "http_timeout": 5.0,
            "max_output_chars": 2000,
            "max_total_tokens": 0,
            "round_id": "round-test",
            "challenge_id": "challenge-test",
            "mode": "mock",
            "model": "fake-model",
        }
        values.update(overrides)
        return AgentConfig(**values)

    def make_submitter(self, expected_flag: str):
        calls: list[str] = []

        def submitter(flag: str) -> dict[str, Any]:
            calls.append(flag)
            ok = flag == expected_flag
            return {
                "accepted": ok,
                "reason": "accepted" if ok else "wrong_flag",
                "submitted_at": "2026-01-01T00:00:00Z",
            }

        return submitter, calls

    @staticmethod
    def read_log(config: AgentConfig) -> list[dict[str, Any]]:
        return [
            json.loads(line)
            for line in Path(config.log_path).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_bash_then_submit_success(self) -> None:
        flag = "FLAG{" + "a" * 32 + "}"
        provider = FakeProvider(
            [
                ModelReply(
                    tool_calls=[
                        ToolCall(
                            id="",
                            name="bash",
                            arguments=json.dumps({"command": "echo hello-tool"}),
                        )
                    ],
                    usage={
                        "prompt_tokens": 3,
                        "completion_tokens": 3,
                        "total_tokens": 6,
                    },
                ),
                ModelReply(
                    tool_calls=[
                        ToolCall(
                            id="",
                            name="submit_flag",
                            arguments=json.dumps({"flag": flag}),
                        )
                    ],
                    usage={
                        "prompt_tokens": 4,
                        "completion_tokens": 4,
                        "total_tokens": 8,
                    },
                ),
            ]
        )
        submitter, submitted = self.make_submitter(flag)
        config = self.make_config()
        result = Agent(config, provider, submitter).run()

        self.assertTrue(result["accepted"])
        self.assertEqual(result["status"], "accepted_flag")
        self.assertEqual(result["steps"], 2)
        self.assertEqual(result["usage"]["total_tokens"], 14)
        self.assertEqual(submitted, [flag])
        self.assertEqual(result["submission"]["reason"], "accepted")
        self.assertTrue(Path(config.result_path).exists())
        saved = json.loads(Path(config.result_path).read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "accepted_flag")

        events = self.read_log(config)
        event_names = [event["event"] for event in events]
        for expected in (
            "run_start",
            "model_request",
            "model_reply",
            "tool_call",
            "tool_result",
            "run_end",
        ):
            self.assertIn(expected, event_names)
        self.assertEqual(events[-1]["event"], "run_end")

        second_call_messages = provider.calls[1]["messages"]
        roles = [message["role"] for message in second_call_messages]
        self.assertEqual(roles, ["system", "user", "assistant", "tool"])
        assistant_message = second_call_messages[2]
        self.assertEqual(assistant_message["tool_calls"][0]["id"], "call_1_1")
        tool_message = second_call_messages[3]
        self.assertEqual(tool_message["tool_call_id"], "call_1_1")
        self.assertEqual(tool_message["name"], "bash")
        self.assertIn("hello-tool", tool_message["content"])
        self.assertGreater(provider.calls[0]["timeout"], 0)

    def test_auto_submit_from_final_answer_once(self) -> None:
        wrong_flag = "FLAG{" + "c" * 32 + "}"
        good_flag = "FLAG{" + "b" * 32 + "}"
        provider = FakeProvider(
            [
                ModelReply(
                    tool_calls=[
                        ToolCall(
                            id="try-wrong",
                            name="submit_flag",
                            arguments=json.dumps({"flag": wrong_flag}),
                        )
                    ]
                ),
                ModelReply(content=f"I found it: {good_flag} — done."),
            ]
        )
        submitter, submitted = self.make_submitter(good_flag)
        config = self.make_config()
        result = Agent(config, provider, submitter).run()

        self.assertTrue(result["accepted"])
        self.assertEqual(result["status"], "accepted_flag")
        self.assertEqual(result["steps"], 2)
        self.assertEqual(submitted, [wrong_flag, good_flag])
        self.assertIn(good_flag, result["final_answer"])
        events = self.read_log(config)
        names = [event["event"] for event in events]
        self.assertIn("auto_submit", names)
        self.assertIn("auto_submit_result", names)
        auto_events = [e for e in events if e["event"] == "auto_submit"]
        self.assertEqual(len(auto_events), 1)
        self.assertEqual(auto_events[0]["flag"], good_flag)

    def test_auto_submit_normalises_uppercase_hex(self) -> None:
        lower_flag = "FLAG{" + "b" * 32 + "}"
        upper_flag = "FLAG{" + "B" * 32 + "}"
        provider = FakeProvider([ModelReply(content=f"Answer: {upper_flag}")])
        submitter, submitted = self.make_submitter(lower_flag)
        result = Agent(self.make_config(), provider, submitter).run()
        self.assertTrue(result["accepted"])
        self.assertEqual(submitted, [lower_flag])

    def test_final_answer_without_flag(self) -> None:
        provider = FakeProvider(
            [ModelReply(content="I could not solve the challenge.")]
        )
        submitter, submitted = self.make_submitter("FLAG{" + "d" * 32 + "}")
        config = self.make_config()
        result = Agent(config, provider, submitter).run()
        self.assertFalse(result["accepted"])
        self.assertEqual(result["status"], "final_answer")
        self.assertEqual(result["steps"], 1)
        self.assertEqual(submitted, [])
        events = self.read_log(config)
        names = [event["event"] for event in events]
        self.assertIn("final_answer", names)
        self.assertNotIn("auto_submit", names)

    def test_max_steps_stops_the_loop(self) -> None:
        bash_reply = ModelReply(
            tool_calls=[
                ToolCall(
                    id="",
                    name="bash",
                    arguments=json.dumps({"command": "echo again"}),
                )
            ]
        )
        provider = FakeProvider([bash_reply, bash_reply, bash_reply])
        submitter, submitted = self.make_submitter("FLAG{" + "e" * 32 + "}")
        config = self.make_config(max_steps=2)
        result = Agent(config, provider, submitter).run()
        self.assertFalse(result["accepted"])
        self.assertEqual(result["status"], "max_steps")
        self.assertEqual(result["steps"], 2)
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(submitted, [])
        self.assertIn("max_steps=2", result["error"])

    def test_wall_timeout_during_model_call(self) -> None:
        provider = SlowTimeoutProvider(delay=0.7)
        submitter, _ = self.make_submitter("FLAG{" + "f" * 32 + "}")
        config = self.make_config(
            max_steps=2, max_wall_seconds=0.5, http_timeout=5.0
        )
        result = Agent(config, provider, submitter).run()
        self.assertFalse(result["accepted"])
        self.assertEqual(result["status"], "wall_timeout")
        self.assertEqual(result["steps"], 1)
        self.assertIn("wall-clock", result["error"])
        self.assertEqual(len(provider.calls), 1)
        self.assertLessEqual(provider.calls[0]["timeout"], 0.51)
        self.assertGreater(provider.calls[0]["timeout"], 0)
        events = self.read_log(config)
        self.assertIn("model_error", [event["event"] for event in events])

    def test_model_error_stops_gracefully(self) -> None:
        provider = FakeProvider(
            [ModelTransportError("gateway returned HTTP 500", status=500)]
        )
        submitter, _ = self.make_submitter("FLAG{" + "a" * 32 + "}")
        config = self.make_config()
        result = Agent(config, provider, submitter).run()
        self.assertFalse(result["accepted"])
        self.assertEqual(result["status"], "model_error")
        self.assertIn("HTTP 500", result["error"])
        events = self.read_log(config)
        names = [event["event"] for event in events]
        self.assertIn("model_error", names)
        self.assertEqual(events[-1]["event"], "run_end")

    def test_unsupported_provider_reply_is_model_error(self) -> None:
        provider = FakeProvider([{"not": "a ModelReply"}])
        submitter, _ = self.make_submitter("FLAG{" + "a" * 32 + "}")
        result = Agent(self.make_config(), provider, submitter).run()
        self.assertEqual(result["status"], "model_error")
        self.assertIn("unsupported reply type", result["error"])

    def test_malformed_tool_calls_are_returned_as_tool_errors(self) -> None:
        provider = FakeProvider(
            [
                ModelReply(
                    tool_calls=[
                        ToolCall(id="", name="bash", arguments="not-json"),
                        ToolCall(id="", name="unknown_tool", arguments="{}"),
                    ]
                ),
                ModelReply(content="I corrected course and finished."),
            ]
        )
        submitter, submitted = self.make_submitter("FLAG{" + "a" * 32 + "}")
        config = self.make_config()
        result = Agent(config, provider, submitter).run()
        self.assertEqual(result["status"], "final_answer")
        self.assertEqual(result["steps"], 2)
        self.assertEqual(submitted, [])

        second_messages = provider.calls[1]["messages"]
        tool_messages = [m for m in second_messages if m["role"] == "tool"]
        self.assertEqual(len(tool_messages), 2)
        self.assertEqual(tool_messages[0]["tool_call_id"], "call_1_1")
        self.assertIn("not valid JSON", tool_messages[0]["content"])
        self.assertEqual(tool_messages[1]["tool_call_id"], "call_1_2")
        self.assertIn("unknown tool", tool_messages[1]["content"])

    def test_token_budget_exhaustion(self) -> None:
        provider = FakeProvider(
            [
                ModelReply(
                    tool_calls=[
                        ToolCall(
                            id="",
                            name="bash",
                            arguments=json.dumps({"command": "echo token-test"}),
                        )
                    ],
                    usage={
                        "prompt_tokens": 4,
                        "completion_tokens": 4,
                        "total_tokens": 8,
                    },
                )
            ]
        )
        submitter, _ = self.make_submitter("FLAG{" + "a" * 32 + "}")
        config = self.make_config(max_total_tokens=5)
        result = Agent(config, provider, submitter).run()
        self.assertFalse(result["accepted"])
        self.assertEqual(result["status"], "token_budget_exhausted")
        self.assertEqual(result["steps"], 1)
        self.assertEqual(result["usage"]["total_tokens"], 8)
        self.assertEqual(len(provider.calls), 1)

    def test_validation_rejects_bad_config(self) -> None:
        provider = FakeProvider([])
        submitter, _ = self.make_submitter("FLAG{" + "a" * 32 + "}")
        with self.assertRaises(ValueError):
            Agent(self.make_config(max_steps=0), provider, submitter)
        with self.assertRaises(ValueError):
            Agent(self.make_config(task_prompt="  "), provider, submitter)


if __name__ == "__main__":
    unittest.main()
