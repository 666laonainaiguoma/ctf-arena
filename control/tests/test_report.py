from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import FakeClock, PROJECT_ROOT  # noqa: E402

from control.ctfarena_control.errors import NotFoundError, ValidationError  # noqa: E402
from control.ctfarena_control.report import build_report, write_report  # noqa: E402
from control.ctfarena_control.store import Store  # noqa: E402


class ReportTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.clock = FakeClock()
        self.store = Store(Path(self._tmp.name) / "arena.sqlite3", clock=self.clock)
        self.addCleanup(self.store.close)

    def _two_solver_round(self):
        self.store.create_round(
            "r1",
            "Report round",
            setter_metadata={"setter": "setter-ai", "difficulty": "medium", "contract": "authoring"},
        )
        self.store.add_team("r1", "setter-ai", name="Setter AI", role="setter")
        self.store.add_team("r1", "judge-ai", name="Judge AI", role="judge")
        _, alpha_token = self.store.add_team(
            "r1",
            "solver-alpha",
            name="Alpha",
            max_wall_seconds=600,
            max_tokens=100,
            max_steps=10,
        )
        _, beta_token = self.store.add_team(
            "r1",
            "solver-beta",
            name="Beta",
            max_wall_seconds=600,
            max_tokens=100_000,
            max_steps=100,
        )
        self.store.add_challenge(
            "r1", "web-1", title="Web One", category="web", points=100, description="Description omitted from report"
        )
        self.store.add_challenge(
            "r1", "crypto-1", title="Crypto One", category="crypto", points=250
        )
        flags = {}
        for team_id in ("solver-alpha", "solver-beta"):
            for challenge_id in ("web-1", "crypto-1"):
                flags[(team_id, challenge_id)] = self.store.issue_flag("r1", team_id, challenge_id)
        self.clock.advance(30)
        self.store.start_round("r1")
        # Start at T. Alpha solves web at T+20; beta solves web at T+45 and crypto at T+60.
        self.clock.advance(20)
        self.store.submit_flag(
            alpha_token, "r1", "web-1", flags[("solver-alpha", "web-1")]
        )
        self.clock.advance(10)
        self.store.submit_flag(
            alpha_token, "r1", "crypto-1", "FLAG{wrong-report}"
        )
        self.clock.advance(15)
        self.store.submit_flag(
            beta_token, "r1", "web-1", flags[("solver-beta", "web-1")]
        )
        self.clock.advance(5)
        self.store.submit_flag(
            alpha_token, "r1", "web-1", flags[("solver-alpha", "web-1")]
        )
        self.clock.advance(10)
        self.store.submit_flag(
            beta_token, "r1", "crypto-1", flags[("solver-beta", "crypto-1")]
        )
        self.store.add_usage("r1", "solver-alpha", tokens=150, steps=12, cost_usd=0.01)
        self.store.add_usage("r1", "solver-beta", tokens=500, steps=5, cost_usd=0.02)
        self.store.close_round("r1")
        narrative = "裁判：两支队伍均遵守隔离规则。"
        self.store.set_judge_narrative("r1", narrative)
        return flags, [alpha_token, beta_token], narrative

    def test_report_structure_leaderboard_elapsed_and_determinism(self) -> None:
        flags, tokens, narrative = self._two_solver_round()
        data, markdown = build_report(self.store, "r1")
        data_again, markdown_again = build_report(self.store, "r1")
        self.assertEqual(data, data_again)
        self.assertEqual(markdown, markdown_again)
        self.assertNotIn("generated_at", data)

        self.assertEqual(data["schema_version"], "ctfarena.control.v1")
        self.assertEqual(data["round"]["id"], "r1")
        self.assertEqual(data["round"]["status"], "closed")
        self.assertEqual(data["round"]["mode"], "challenge_authoring")
        self.assertEqual(
            data["round"]["setter_metadata"],
            {"setter": "setter-ai", "difficulty": "medium", "contract": "authoring"},
        )
        self.assertNotIn("description", data["challenges"][0])

        # Challenges and solvers are ordered deterministically by ID.
        self.assertEqual([c["id"] for c in data["challenges"]], ["crypto-1", "web-1"])
        self.assertEqual([s["team_id"] for s in data["solvers"]], ["solver-alpha", "solver-beta"])

        summary = data["summary"]
        self.assertEqual(summary["solver_teams"], 2)
        self.assertEqual(summary["challenges"], 2)
        self.assertEqual(summary["total_submissions"], 5)
        self.assertEqual(
            summary["submissions_by_reason"],
            {"accepted": 3, "already_solved": 1, "wrong_flag": 1},
        )
        self.assertEqual(summary["points_awarded"], 450)

        self.assertEqual(
            [entry["team_id"] for entry in data["leaderboard"]],
            ["solver-beta", "solver-alpha"],
        )
        self.assertEqual([entry["rank"] for entry in data["leaderboard"]], [1, 2])
        top = data["leaderboard"][0]
        self.assertEqual(top["total_points"], 350)
        self.assertEqual(top["solved_count"], 2)
        self.assertEqual(top["total_solve_seconds"], 105.0)
        self.assertEqual(top["tokens"], 500)
        self.assertEqual(top["steps"], 5)
        self.assertEqual(top["cost_usd"], 0.02)
        second = data["leaderboard"][1]
        self.assertEqual(second["total_points"], 100)
        self.assertEqual(second["solved_count"], 1)
        self.assertEqual(second["total_solve_seconds"], 20.0)

        alpha = data["solvers"][0]
        beta = data["solvers"][1]
        self.assertEqual(alpha["total_points"], 100)
        self.assertEqual(alpha["solved_count"], 1)
        self.assertEqual(alpha["over_budget"], {"tokens": True, "steps": True})
        self.assertEqual(alpha["budget"], {"max_wall_seconds": 600, "max_tokens": 100, "max_steps": 10})
        self.assertEqual(alpha["usage"], {"tokens": 150, "steps": 12, "cost_usd": 0.01})
        self.assertEqual(beta["over_budget"], {"tokens": False, "steps": False})
        alpha_solves = {entry["challenge_id"]: entry for entry in alpha["solves"]}
        self.assertFalse(alpha_solves["crypto-1"]["solved"])
        self.assertEqual(alpha_solves["crypto-1"]["points_awarded"], 0)
        self.assertTrue(alpha_solves["web-1"]["solved"])
        self.assertEqual(alpha_solves["web-1"]["points_awarded"], 100)
        self.assertEqual(alpha_solves["web-1"]["elapsed_seconds"], 20.0)
        self.assertEqual(alpha_solves["web-1"]["submitted_at"], "2026-01-02T03:04:55.000Z")
        beta_solves = {entry["challenge_id"]: entry for entry in beta["solves"]}
        self.assertEqual(beta_solves["web-1"]["elapsed_seconds"], 45.0)
        self.assertEqual(beta_solves["crypto-1"]["elapsed_seconds"], 60.0)
        self.assertEqual(beta_solves["crypto-1"]["points_awarded"], 250)

        self.assertEqual(
            [record["reason"] for record in data["submissions"]],
            ["accepted", "wrong_flag", "accepted", "already_solved", "accepted"],
        )
        self.assertEqual(
            [record["points_awarded"] for record in data["submissions"]],
            [100, 0, 100, 0, 250],
        )
        self.assertEqual(data["judge"], {"narrative": narrative, "narrative_provided": True})

        # Markdown rendering: headings, ordering, numbers and judge section.
        for heading in (
            "# CTF Arena 赛务报告",
            "## 概要",
            "## 题目",
            "## 排行榜",
            "## 解题队伍明细",
            "## 提交审计",
            "## 裁判叙述",
        ):
            self.assertIn(heading, markdown)
        self.assertIn("| 1 | `solver-beta` Beta | 350 | 2 | 105.000 | 500 | 5 | 0.020000 |", markdown)
        self.assertIn("| 2 | `solver-alpha` Alpha | 100 | 1 | 20.000 | 150 | 12 | 0.010000 |", markdown)
        self.assertIn("已解出，首解提交 #1，用时 20.000 秒，得分 100", markdown)
        self.assertIn("`crypto-1`：未解出", markdown)
        self.assertIn(narrative, markdown)
        self.assertNotIn("Description omitted from report", markdown)
        self.assertTrue(markdown.endswith("\n"))

        # Neither flags nor bearer tokens may leak into the report.
        serialized = json.dumps(data, ensure_ascii=False) + markdown
        for secret in list(flags.values()) + tokens:
            self.assertNotIn(secret, serialized)
        self.assertNotIn("FLAG{wrong-report}", serialized)

    def test_judge_override_generated_at_and_write_report(self) -> None:
        _, _, stored_narrative = self._two_solver_round()
        override = "Override narrative: judge looked at the evidence."
        generated_at = "2026-12-31T00:00:00Z"
        data, markdown = build_report(
            self.store, "r1", judge_narrative=override, generated_at=generated_at
        )
        self.assertEqual(data["judge"], {"narrative": override, "narrative_provided": True})
        self.assertEqual(data["generated_at"], generated_at)
        self.assertIn("报告生成时间：2026-12-31T00:00:00Z", markdown)
        self.assertIn(override, markdown)
        self.assertNotIn(stored_narrative, markdown)

        data_default, markdown_default = build_report(self.store, "r1")
        self.assertEqual(data_default["judge"]["narrative"], stored_narrative)
        self.assertNotIn("generated_at", data_default)

        out = Path(self._tmp.name) / "out"
        files = write_report(
            self.store,
            "r1",
            out,
            judge_narrative=override,
            generated_at=generated_at,
            basename="final",
        )
        self.assertEqual(set(files), {"json", "markdown"})
        json_path = Path(files["json"])
        markdown_path = Path(files["markdown"])
        self.assertTrue(json_path.is_file())
        self.assertTrue(markdown_path.is_file())
        self.assertEqual(json.loads(json_path.read_text(encoding="utf-8")), data)
        self.assertEqual(markdown_path.read_text(encoding="utf-8"), markdown)

        files2 = write_report(self.store, "r1", out / "nested", basename="stored")
        self.assertEqual(
            json.loads(Path(files2["json"]).read_text(encoding="utf-8")), data_default
        )
        self.assertEqual(
            Path(files2["markdown"]).read_text(encoding="utf-8"), markdown_default
        )

        with self.assertRaises(ValidationError) as ctx:
            write_report(self.store, "r1", out, basename="../escape")
        self.assertEqual(ctx.exception.code, "invalid_basename")
        self.assertFalse((out.parent / "escape.json").exists())

        with self.assertRaises(ValidationError) as ctx:
            build_report(self.store, "r1", judge_narrative="x" * 100_001)
        self.assertEqual(ctx.exception.code, "invalid_judge_narrative")
        with self.assertRaises(ValidationError):
            build_report(self.store, "r1", generated_at=123)  # type: ignore[arg-type]
        with self.assertRaises(NotFoundError):
            build_report(self.store, "missing")

    def test_empty_round_and_markdown_escaping(self) -> None:
        self.store.create_round("r-empty", "Empty | Round")
        _, token = self.store.add_team("r-empty", "solver-x", name="Team | Pipe\nLine")
        self.store.add_challenge("r-empty", "web-1", title="Title | With Pipe")
        flag = self.store.issue_flag("r-empty", "solver-x", "web-1")

        data, markdown = build_report(self.store, "r-empty")
        self.assertEqual(data["judge"], {"narrative": None, "narrative_provided": False})
        self.assertEqual(
            data["summary"],
            {
                "solver_teams": 1,
                "challenges": 1,
                "total_submissions": 0,
                "submissions_by_reason": {},
                "points_awarded": 0,
            },
        )
        self.assertEqual(data["leaderboard"][0]["total_points"], 0)
        self.assertEqual(data["leaderboard"][0]["total_solve_seconds"], 0.0)
        self.assertFalse(data["solvers"][0]["solves"][0]["solved"])
        self.assertIn("_（裁判尚未提交叙述。）_", markdown)
        self.assertIn("## 裁判叙述", markdown)
        self.assertIn("（暂无提交）", markdown)
        self.assertIn("`solver-x` Team \\| Pipe<br>Line", markdown)
        self.assertIn("Title \\| With Pipe", markdown)
        self.assertNotIn(flag, markdown)
        self.assertNotIn(token, json.dumps(data))
        self.assertNotIn("Team | Pipe\nLine", markdown)

    def test_report_without_any_team_or_challenge(self) -> None:
        self.store.create_round("r-zero", "Zero round")
        data, markdown = build_report(self.store, "r-zero")
        self.assertEqual(data["leaderboard"], [])
        self.assertEqual(data["solvers"], [])
        self.assertEqual(data["challenges"], [])
        self.assertIn("（无题目）", markdown)
        self.assertIn("（无解题队伍）", markdown)
        self.assertEqual(data["summary"]["total_submissions"], 0)


if __name__ == "__main__":
    unittest.main()
