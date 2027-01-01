from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import PROJECT_ROOT  # noqa: E402

from control.ctfarena_control.cli import main  # noqa: E402


class CliTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.db = str(self.tmp / "arena.sqlite3")

    def _run(self, args: list[str], env: dict[str, str] | None = None):
        stdout = io.StringIO()
        stderr = io.StringIO()
        env_update = env or {}
        with patch.dict(os.environ, env_update, clear=False):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = main(args)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_demo_cli_is_secret_free_and_reproducible(self) -> None:
        out_dir = self.tmp / "demo"
        code, stdout, stderr = self._run(["demo", "--out", str(out_dir)])
        self.assertEqual(code, 0, stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["round_id"], "demo-round")
        for key in ("database", "report_json", "report_markdown"):
            self.assertTrue(Path(payload[key]).is_file(), key)
        self.assertNotIn("FLAG{", stdout)
        self.assertNotIn("token", stdout.lower())
        self.assertNotIn("password", stdout.lower())

        report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["schema_version"], "ctfarena.control.v1")
        self.assertEqual(report["round"]["status"], "closed")
        self.assertEqual(report["summary"]["solver_teams"], 2)
        self.assertEqual(report["summary"]["challenges"], 2)
        self.assertEqual(report["summary"]["total_submissions"], 6)
        self.assertEqual(
            report["summary"]["submissions_by_reason"],
            {"accepted": 3, "already_solved": 1, "round_not_running": 1, "wrong_flag": 1},
        )
        self.assertEqual(report["summary"]["points_awarded"], 550)
        self.assertEqual(
            [(entry["team_id"], entry["total_points"]) for entry in report["leaderboard"]],
            [("solver-beta", 400), ("solver-alpha", 150)],
        )
        markdown = (out_dir / "report.md").read_text(encoding="utf-8")
        self.assertIn("# CTF Arena 赛务报告", markdown)
        self.assertIn("## 裁判叙述", markdown)
        self.assertIn("离线演示", markdown)
        for artifact in ("report.json", "report.md"):
            self.assertNotIn("FLAG{", (out_dir / artifact).read_text(encoding="utf-8"))
        self.assertNotIn(b"FLAG{", (out_dir / "arena.sqlite3").read_bytes())

        # Refusing to overwrite a non-empty demo output directory.
        second_code, second_out, second_err = self._run(["demo", "--out", str(out_dir)])
        self.assertEqual(second_code, 2)
        self.assertEqual(second_out, "")
        self.assertIn("demo_out_not_empty", second_err)
        self.assertNotIn("Traceback", second_err)

    def test_cli_lifecycle_submit_and_report(self) -> None:
        exec_round = self._run(
            [
                "--db", self.db, "create-round", "--round-id", "cli-round", "--name", "CLI Round",
                "--setter-metadata", json.dumps({"setter": "cli-setter"}),
            ]
        )
        self.assertEqual(exec_round[0], 0, exec_round[2])
        self.assertEqual(json.loads(exec_round[1])["status"], "created")

        added_team = self._run(
            [
                "--db", self.db, "add-team", "--round-id", "cli-round", "--team-id", "solver-a",
                "--max-wall-seconds", "300", "--max-tokens", "5000", "--max-steps", "20",
            ]
        )
        self.assertEqual(added_team[0], 0, added_team[2])
        team_payload = json.loads(added_team[1])
        token = team_payload["token"]
        self.assertEqual(team_payload["team"]["id"], "solver-a")
        self.assertEqual(team_payload["team"]["budget"]["max_tokens"], 5000)

        added_challenge = self._run(
            [
                "--db", self.db, "add-challenge", "--round-id", "cli-round",
                "--challenge-id", "web-1", "--title", "Web One", "--points", "120", "--category", "web",
            ]
        )
        self.assertEqual(added_challenge[0], 0, added_challenge[2])
        self.assertEqual(json.loads(added_challenge[1])["points"], 120)

        issued = self._run(
            [
                "--db", self.db, "issue-flag", "--round-id", "cli-round",
                "--team-id", "solver-a", "--challenge-id", "web-1",
            ]
        )
        self.assertEqual(issued[0], 0, issued[2])
        issued_payload = json.loads(issued[1])
        flag = issued_payload["flag"]
        self.assertRegex(flag, r"^FLAG\{[0-9a-f]{32}\}$")

        started = self._run(["--db", self.db, "start-round", "--round-id", "cli-round"])
        self.assertEqual(started[0], 0, started[2])
        self.assertEqual(json.loads(started[1])["status"], "running")

        # Wrong attempt via env vars.
        wrong = self._run(
            [
                "--db", self.db, "submit", "--round-id", "cli-round", "--challenge-id", "web-1",
            ],
            env={"CTFARENA_TEAM_TOKEN": token, "CTFARENA_FLAG": "FLAG{cli-wrong}"},
        )
        self.assertEqual(wrong[0], 0, wrong[2])
        self.assertEqual(json.loads(wrong[1])["reason"], "wrong_flag")
        self.assertNotIn(flag, wrong[1])

        # Empty env values should fail authentication rather than crash.
        no_token = self._run(
            [
                "--db", self.db, "submit", "--round-id", "cli-round", "--challenge-id", "web-1",
            ],
            env={"CTFARENA_TEAM_TOKEN": "", "CTFARENA_FLAG": flag},
        )
        self.assertEqual(no_token[0], 2)
        self.assertIn("invalid_token", no_token[2])

        accepted = self._run(
            [
                "--db", self.db, "submit", "--round-id", "cli-round", "--challenge-id", "web-1",
            ],
            env={"CTFARENA_TEAM_TOKEN": token, "CTFARENA_FLAG": flag},
        )
        self.assertEqual(accepted[0], 0, accepted[2])
        accepted_payload = json.loads(accepted[1])
        self.assertTrue(accepted_payload["accepted"])
        self.assertEqual(accepted_payload["points"], 120)
        self.assertNotIn(flag, accepted[1])

        usage = self._run(
            [
                "--db", self.db, "usage", "--round-id", "cli-round", "--team-id", "solver-a",
                "--tokens", "300", "--steps", "4", "--cost-usd", "0.015",
            ]
        )
        self.assertEqual(usage[0], 0, usage[2])
        self.assertEqual(json.loads(usage[1])["usage"]["tokens"], 300)

        closed = self._run(["--db", self.db, "close-round", "--round-id", "cli-round"])
        self.assertEqual(closed[0], 0, closed[2])
        self.assertEqual(json.loads(closed[1])["status"], "closed")

        narrative_file = self.tmp / "narrative.md"
        narrative_file.write_text("裁判：CLI 生命周期测试完成。", encoding="utf-8")
        narrative = self._run(
            [
                "--db", self.db, "set-judge-narrative", "--round-id", "cli-round",
                "--file", str(narrative_file),
            ]
        )
        self.assertEqual(narrative[0], 0, narrative[2])
        self.assertEqual(json.loads(narrative[1])["judge_narrative"], "裁判：CLI 生命周期测试完成。")

        report_dir = self.tmp / "report-out"
        report = self._run(
            [
                "--db", self.db, "report", "--round-id", "cli-round", "--out", str(report_dir),
            ]
        )
        self.assertEqual(report[0], 0, report[2])
        report_payload = json.loads(report[1])
        self.assertTrue(Path(report_payload["json"]).is_file())
        self.assertTrue(Path(report_payload["markdown"]).is_file())
        report_data = json.loads(Path(report_payload["json"]).read_text(encoding="utf-8"))
        self.assertEqual(report_data["summary"]["points_awarded"], 120)
        self.assertEqual(report_data["judge"]["narrative"], "裁判：CLI 生命周期测试完成。")
        self.assertEqual(report_data["leaderboard"][0]["total_points"], 120)
        self.assertNotIn(flag, Path(report_payload["json"]).read_text(encoding="utf-8"))
        self.assertNotIn(token, Path(report_payload["json"]).read_text(encoding="utf-8"))
        self.assertNotIn("FLAG{", Path(report_payload["json"]).read_text(encoding="utf-8"))

        # CLI error path: invalid ID must return 2 with a clean error, no traceback.
        bad = self._run(["--db", self.db, "create-round", "--round-id", "bad id!", "--name", "Bad"])
        self.assertEqual(bad[0], 2)
        self.assertEqual(bad[1], "")
        self.assertIn("invalid_id", bad[2])
        self.assertNotIn("Traceback", bad[2])

    def test_serve_requires_admin_token_env(self) -> None:
        code, stdout, stderr = self._run(
            ["--db", self.db, "serve"],
            env={"CTFARENA_ADMIN_TOKEN": ""},
        )
        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("missing_admin_token", stderr)
        self.assertNotIn("Traceback", stderr)


if __name__ == "__main__":
    unittest.main()
