from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_runtime.cli import main  # noqa: E402


def env_without_arena(**extra: str) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("ARENA_")}
    env.update(extra)
    return env


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.paths = {
            "workdir": self.root / "work",
            "log": self.root / "logs" / "run.jsonl",
            "result": self.root / "out" / "result.json",
        }

    def common_args(self) -> list[str]:
        return [
            "--mode",
            "mock",
            "--workdir",
            str(self.paths["workdir"]),
            "--log-path",
            str(self.paths["log"]),
            "--result-path",
            str(self.paths["result"]),
            "--max-output-chars",
            "2000",
        ]

    def test_mock_mode_end_to_end_offline(self) -> None:
        env = env_without_arena(
            ARENA_GATEWAY_TOKEN="gateway-secret-should-not-leak",
            ARENA_TEAM_TOKEN="team-secret-should-not-leak",
            ARENA_GATEWAY_URL="http://127.0.0.1:9/v1",
        )
        args = self.common_args() + ["--task-prompt", "Offline CLI smoke test."]
        with mock.patch.dict(os.environ, env, clear=True):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                rc = main(args)
        self.assertEqual(rc, 0)
        result = json.loads(self.paths["result"].read_text(encoding="utf-8"))
        self.assertTrue(result["accepted"])
        self.assertEqual(result["status"], "accepted_flag")
        self.assertEqual(result["steps"], 2)
        self.assertEqual(result["mode"], "mock")
        self.assertNotIn("gateway-secret-should-not-leak", output.getvalue())
        self.assertNotIn("team-secret-should-not-leak", output.getvalue())

        log_text = self.paths["log"].read_text(encoding="utf-8")
        self.assertNotIn("gateway-secret-should-not-leak", log_text)
        self.assertNotIn("team-secret-should-not-leak", log_text)
        events = [json.loads(line) for line in log_text.splitlines() if line.strip()]
        names = [event["event"] for event in events]
        self.assertEqual(names[0], "run_start")
        self.assertEqual(names[-1], "run_end")
        self.assertTrue(events[-1]["accepted"])
        self.assertEqual(events[-1]["status"], "accepted_flag")
        self.assertIn("model_request", names)
        self.assertIn("tool_call", names)

    def test_prompt_files_are_read_and_logged(self) -> None:
        task_file = self.root / "task.txt"
        system_file = self.root / "system.txt"
        task_file.write_text("Solve the file-driven task.", encoding="utf-8")
        system_file.write_text("You are a file-driven system prompt.", encoding="utf-8")
        args = self.common_args() + [
            "--task-prompt-file",
            str(task_file),
            "--system-prompt-file",
            str(system_file),
        ]
        with mock.patch.dict(os.environ, env_without_arena(), clear=True):
            with contextlib.redirect_stdout(io.StringIO()):
                rc = main(args)
        self.assertEqual(rc, 0)
        events = [
            json.loads(line)
            for line in self.paths["log"].read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        run_start = next(e for e in events if e["event"] == "run_start")
        self.assertEqual(run_start["task_prompt"], "Solve the file-driven task.")
        self.assertEqual(
            run_start["system_prompt"], "You are a file-driven system prompt."
        )

    def test_live_mode_requires_credentials_and_task(self) -> None:
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, env_without_arena(), clear=True):
            with contextlib.redirect_stderr(stderr):
                rc = main(["--mode", "live", "--task-prompt", "Solve the challenge."])
        self.assertEqual(rc, 1)
        self.assertIn("required in live mode", stderr.getvalue())
        self.assertFalse(self.paths["log"].exists())

    def test_live_mode_requires_task_prompt(self) -> None:
        stderr = io.StringIO()
        args = [
            "--mode",
            "live",
            "--task-prompt",
            "",
            "--gateway-token",
            "g",
            "--team-token",
            "t",
            "--gateway-url",
            "http://127.0.0.1:8081/v1",
            "--submit-url",
            "http://127.0.0.1:8080/api/v1/submissions",
            "--round-id",
            "r",
            "--challenge-id",
            "c",
        ]
        with mock.patch.dict(os.environ, env_without_arena(), clear=True):
            with contextlib.redirect_stderr(stderr):
                rc = main(args)
        self.assertEqual(rc, 1)
        self.assertIn("task prompt", stderr.getvalue())

    def test_invalid_numeric_environment_variable(self) -> None:
        stderr = io.StringIO()
        env = env_without_arena(ARENA_MAX_STEPS="many")
        args = self.common_args() + ["--task-prompt", "Offline CLI smoke test."]
        with mock.patch.dict(os.environ, env, clear=True):
            with contextlib.redirect_stderr(stderr):
                rc = main(args)
        self.assertEqual(rc, 1)
        self.assertIn("ARENA_MAX_STEPS must be an integer", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
