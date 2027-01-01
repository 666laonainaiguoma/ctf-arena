from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for path in (str(ROOT), str(HERE)):
    if path not in sys.path:
        sys.path.insert(0, path)

from agent_runtime.tools import (  # noqa: E402
    TOOLS,
    ControlPlaneSubmitter,
    ToolRunner,
)
from support import LocalHTTPServer  # noqa: E402


def python_command(code: str) -> str:
    return f'"{sys.executable}" -c "{code}"'


class ToolRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.workdir = Path(self._tmp.name) / "work"

    def test_tool_schemas_expose_bash_and_submit_flag(self) -> None:
        names = [item["function"]["name"] for item in TOOLS]
        self.assertEqual(names, ["bash", "submit_flag"])
        self.assertEqual(
            TOOLS[0]["function"]["parameters"]["required"], ["command"]
        )
        self.assertEqual(
            TOOLS[1]["function"]["parameters"]["required"], ["flag"]
        )

    def test_bash_success_uses_workdir(self) -> None:
        runner = ToolRunner(self.workdir, command_timeout=5, max_output_chars=2000)
        result = runner.execute(
            "bash", json.dumps({"command": "echo hello-ctf > marker.txt && echo hello-ctf"})
        )
        self.assertIn("exit_code: 0", result.content)
        self.assertIn("timed_out: false", result.content)
        self.assertIn("hello-ctf", result.content)
        self.assertFalse(result.accepted)
        self.assertIsNone(result.submission)
        marker = self.workdir / "marker.txt"
        self.assertTrue(marker.exists())
        self.assertIn("hello-ctf", marker.read_text(encoding="utf-8", errors="replace"))

    def test_bash_output_is_truncated_within_cap(self) -> None:
        cap = 320
        runner = ToolRunner(self.workdir, command_timeout=5, max_output_chars=cap)
        result = runner.execute(
            "bash", json.dumps({"command": python_command("print('X' * 5000)")})
        )
        self.assertLessEqual(len(result.content), cap)
        self.assertIn("truncated", result.content)
        self.assertLess(result.content.count("X"), 5000)

    def test_bash_timeout_kills_process_and_reports_it(self) -> None:
        runner = ToolRunner(self.workdir, command_timeout=10, max_output_chars=2000)
        started = time.monotonic()
        result = runner.execute(
            "bash",
            json.dumps({"command": python_command("import time; time.sleep(5)")}),
            timeout=0.3,
        )
        elapsed = time.monotonic() - started
        self.assertIn("timed_out: true", result.content)
        self.assertLess(elapsed, 4.0)
        self.assertNotEqual(result.content.splitlines()[0], "exit_code: 0")

    def test_bash_stdin_closed_and_environment_stripped(self) -> None:
        secrets = {
            "ARENA_GATEWAY_TOKEN": "gateway-secret",
            "ARENA_TEAM_TOKEN": "team-secret",
            "ARENA_CUSTOM_FLAG": "flag-secret",
            "SOME_API_KEY": "api-secret",
            "SOME_TOKEN": "token-secret",
        }
        code = (
            "import os; "
            "keys=['ARENA_GATEWAY_TOKEN','ARENA_TEAM_TOKEN','ARENA_CUSTOM_FLAG',"
            "'SOME_API_KEY','SOME_TOKEN']; "
            "print('|'.join(os.environ.get(k, 'MISSING') for k in keys))"
        )
        with mock.patch.dict(os.environ, secrets, clear=False):
            runner = ToolRunner(self.workdir, command_timeout=5, max_output_chars=2000)
            result = runner.execute(
                "bash", json.dumps({"command": python_command(code)})
            )
        self.assertIn("exit_code: 0", result.content)
        self.assertIn("MISSING|MISSING|MISSING|MISSING|MISSING", result.content)
        for value in secrets.values():
            self.assertNotIn(value, result.content)

    def test_invalid_arguments_and_unknown_tools_do_not_raise(self) -> None:
        runner = ToolRunner(self.workdir, command_timeout=5, max_output_chars=2000)
        invalid_json = runner.execute("bash", "not-json")
        self.assertIn("Tool error", invalid_json.content)
        non_object = runner.execute("bash", json.dumps(["echo", "hi"]))
        self.assertIn("JSON object", non_object.content)
        missing_command = runner.execute("bash", "{}")
        self.assertIn("requires", missing_command.content)
        unknown = runner.execute("no_such_tool", "{}")
        self.assertIn("unknown tool", unknown.content)
        empty_name = runner.execute("", "{}")
        self.assertIn("missing or invalid tool name", empty_name.content)

    def test_submit_flag_accepts_rejects_and_survives_errors(self) -> None:
        calls: list[str] = []

        def submitter(flag: str) -> dict[str, object]:
            calls.append(flag)
            return {
                "accepted": flag == "FLAG{good}",
                "reason": "accepted" if flag == "FLAG{good}" else "wrong_flag",
            }

        runner = ToolRunner(self.workdir, command_timeout=5, max_output_chars=2000, submitter=submitter)
        accepted = runner.execute("submit_flag", json.dumps({"flag": "FLAG{good}"}))
        self.assertTrue(accepted.accepted)
        self.assertEqual(accepted.submission, {"accepted": True, "reason": "accepted"})
        self.assertEqual(calls, ["FLAG{good}"])

        rejected = runner.execute("submit_flag", json.dumps({"flag": "FLAG{bad}"}))
        self.assertFalse(rejected.accepted)
        self.assertEqual(rejected.submission["reason"], "wrong_flag")

        missing = runner.execute("submit_flag", "{}")
        self.assertIn("requires", missing.content)

        def broken(flag: str) -> dict[str, object]:
            raise RuntimeError("network down")

        broken_runner = ToolRunner(
            self.workdir, command_timeout=5, max_output_chars=2000, submitter=broken
        )
        broken_result = broken_runner.execute(
            "submit_flag", json.dumps({"flag": "FLAG{x}"})
        )
        self.assertFalse(broken_result.accepted)
        self.assertEqual(broken_result.submission["reason"], "submission_error")
        self.assertIn("network down", broken_result.content)

        no_submit_runner = ToolRunner(self.workdir, command_timeout=5, max_output_chars=2000)
        unconfigured = no_submit_runner.execute(
            "submit_flag", json.dumps({"flag": "FLAG{x}"})
        )
        self.assertFalse(unconfigured.accepted)
        self.assertEqual(
            unconfigured.submission["reason"], "submission_not_configured"
        )

    def test_control_plane_submitter_http_contract(self) -> None:
        def responder(request: dict[str, object]) -> tuple[int, object]:
            body = request["body"]
            assert isinstance(body, dict)
            if body.get("flag") == "FLAG{good}":
                return 200, {
                    "accepted": True,
                    "reason": "accepted",
                    "submitted_at": "2026-01-01T00:00:00Z",
                    "points": 100,
                }
            return 200, {"accepted": False, "reason": "wrong_flag"}

        with LocalHTTPServer(responder) as server:
            submitter = ControlPlaneSubmitter(
                server.base_url + "/api/v1/submissions",
                "team-secret-token",
                "round-1",
                "challenge-1",
                timeout=5,
            )
            response = submitter("FLAG{good}")
            self.assertTrue(response["accepted"])
            self.assertEqual(len(server.requests), 1)
            request = server.requests[0]
            self.assertEqual(request["path"], "/api/v1/submissions")
            self.assertEqual(
                request["headers"]["authorization"], "Bearer team-secret-token"
            )
            self.assertEqual(
                request["body"],
                {
                    "round_id": "round-1",
                    "challenge_id": "challenge-1",
                    "flag": "FLAG{good}",
                },
            )
            rejected = submitter("FLAG{bad}")
            self.assertFalse(rejected["accepted"])
            self.assertEqual(rejected["reason"], "wrong_flag")
            self.assertNotIn("team-secret-token", json.dumps(response))

    def test_control_plane_submitter_http_error_preserves_reason(self) -> None:
        with LocalHTTPServer(
            lambda request: (401, {"accepted": False, "reason": "invalid_token"})
        ) as server:
            submitter = ControlPlaneSubmitter(
                server.base_url + "/api/v1/submissions",
                "bad-token",
                "round-1",
                "challenge-1",
                timeout=5,
            )
            response = submitter("FLAG{x}")
        self.assertFalse(response["accepted"])
        self.assertEqual(response["reason"], "invalid_token")
        self.assertEqual(response["http_status"], 401)
        self.assertNotIn("bad-token", json.dumps(response))


if __name__ == "__main__":
    unittest.main()
