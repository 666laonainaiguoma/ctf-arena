from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import FakeClock, PROJECT_ROOT  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from control.ctfarena_control.api import create_app  # noqa: E402
from control.ctfarena_control.store import Store, format_timestamp  # noqa: E402


class ApiTestCase(unittest.TestCase):
    ADMIN_TOKEN = "test-admin-token-0123456789"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.clock = FakeClock()
        self.store = Store(Path(self._tmp.name) / "arena.sqlite3", clock=self.clock)
        self.addCleanup(self.store.close)
        self.app = create_app(
            self.store,
            admin_token=self.ADMIN_TOKEN,
            max_submission_bytes=1024,
        )
        self._client_cm = TestClient(self.app)
        self.client = self._client_cm.__enter__()
        self.addCleanup(self._client_cm.__exit__, None, None, None)
        self.admin = {"Authorization": f"Bearer {self.ADMIN_TOKEN}"}
        self._secrets: list[str] = []

    def tearDown(self) -> None:
        # Defensive: no test should ever put secret material in a response,
        # except the one-time token/flag issuance responses checked explicitly.
        self._secrets.clear()

    # ------------------------------------------------------------------ helpers

    def _create_round(self, round_id: str = "round-1", **overrides):
        body = {
            "id": round_id,
            "name": "Test round",
            "mode": "challenge_authoring",
            "setter_metadata": {"setter": "setter-ai", "difficulty": "easy"},
        }
        body.update(overrides)
        response = self.client.post("/api/v1/admin/rounds", headers=self.admin, json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def _add_team(self, round_id: str, team_id: str, **overrides):
        body = {"id": team_id}
        body.update(overrides)
        response = self.client.post(
            f"/api/v1/admin/rounds/{round_id}/teams", headers=self.admin, json=body
        )
        self.assertEqual(response.status_code, 201, response.text)
        payload = response.json()
        self._secrets.append(payload["token"])
        return payload

    def _add_challenge(self, round_id: str, challenge_id: str, **overrides):
        body = {"id": challenge_id, "title": "Challenge", "points": 100}
        body.update(overrides)
        response = self.client.post(
            f"/api/v1/admin/rounds/{round_id}/challenges", headers=self.admin, json=body
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def _issue_flag(self, round_id: str, team_id: str, challenge_id: str):
        response = self.client.post(
            f"/api/v1/admin/rounds/{round_id}/flags",
            headers=self.admin,
            json={"team_id": team_id, "challenge_id": challenge_id},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        payload = response.json()
        self._secrets.append(payload["flag"])
        return payload

    def _start(self, round_id: str = "round-1"):
        response = self.client.post(
            f"/api/v1/admin/rounds/{round_id}/start", headers=self.admin
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _close(self, round_id: str = "round-1"):
        response = self.client.post(
            f"/api/v1/admin/rounds/{round_id}/close", headers=self.admin
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _submit(self, token: str, body, headers: dict | None = None):
        request_headers = {"Authorization": f"Bearer {token}"}
        if headers:
            request_headers.update(headers)
        return self.client.post("/api/v1/submissions", headers=request_headers, json=body)

    def _setup_running_round(self, with_judge: bool = False, points: int = 100):
        self._create_round()
        alpha = self._add_team("round-1", "solver-a", name="Solver A")
        beta = self._add_team("round-1", "solver-b", name="Solver B")
        judge = self._add_team("round-1", "judge-ai", name="Judge AI", role="judge") if with_judge else None
        self._add_challenge("round-1", "web-1", title="Web One", category="web", points=points)
        alpha_flag = self._issue_flag("round-1", "solver-a", "web-1")["flag"]
        beta_flag = self._issue_flag("round-1", "solver-b", "web-1")["flag"]
        self._start()
        return alpha, beta, judge, alpha_flag, beta_flag

    # ------------------------------------------------------------------ tests

    def test_healthz_and_admin_authentication(self) -> None:
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["service"], "ctfarena-control")
        self.assertIn("version", payload)
        self.assertIn("schema_version", payload)

        body = {"id": "r-noauth", "name": "No auth"}
        self.assertEqual(self.client.post("/api/v1/admin/rounds", json=body).status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/v1/admin/rounds",
                headers={"Authorization": "Bearer wrong-admin-token"},
                json=body,
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/admin/rounds",
                headers={"Authorization": "Basic abc"},
                json=body,
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/v1/admin/rounds", headers=self.admin, json=body).status_code,
            201,
        )

        no_admin_app = create_app(self.store, admin_token=None)
        with TestClient(no_admin_app) as other:
            self.assertEqual(other.get("/healthz").status_code, 200)
            denied = other.post(
                "/api/v1/admin/rounds",
                headers=self.admin,
                json={"id": "r-disabled", "name": "Disabled"},
            )
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(denied.json()["error"], "admin_disabled")
            self.assertNotIn("traceback", denied.text.lower())

    def test_full_http_round_flow_and_no_flag_echo(self) -> None:
        self._create_round()
        self.assertEqual(
            self.store.get_round("round-1").setter_metadata,
            {"setter": "setter-ai", "difficulty": "easy"},
        )
        alpha = self._add_team(
            "round-1", "solver-a", name="Solver A", max_wall_seconds=900, max_tokens=50_000, max_steps=40
        )
        beta = self._add_team("round-1", "solver-b", name="Solver B")
        judge = self._add_team("round-1", "judge-ai", name="Judge AI", role="judge")
        setter = self._add_team("round-1", "setter-ai", name="Setter AI", role="setter")
        self.assertEqual(alpha["team"]["role"], "solver")
        self.assertEqual(alpha["team"]["budget"]["max_wall_seconds"], 900)
        self.assertEqual(alpha["team"]["budget"]["max_tokens"], 50_000)
        self.assertEqual(alpha["team"]["usage"], {"tokens": 0, "steps": 0, "cost_usd": 0.0})
        for issued in (alpha, beta, judge, setter):
            self.assertNotIn("token_hash", issued["team"])
            self.assertTrue(issued["token"])
            self.assertNotIn(issued["token"], json.dumps(issued["team"]))

        challenge = self._add_challenge(
            "round-1", "web-1", title="Web One", category="web", points=200, description="Test web challenge"
        )
        self.assertEqual(challenge["points"], 200)
        self.assertEqual(challenge["description"], "Test web challenge")

        alpha_issued = self._issue_flag("round-1", "solver-a", "web-1")
        beta_issued = self._issue_flag("round-1", "solver-b", "web-1")
        alpha_flag = alpha_issued["flag"]
        beta_flag = beta_issued["flag"]
        self.assertRegex(alpha_flag, r"^FLAG\{[0-9a-f]{32}\}$")
        self.assertNotEqual(alpha_flag, beta_flag)

        started = self._start()
        self.assertEqual(started["status"], "running")
        self.assertEqual(started["started_at"], format_timestamp(self.clock.current))
        usage_response = self.client.post(
            "/api/v1/admin/rounds/round-1/teams/solver-a/usage",
            headers=self.admin,
            json={"tokens": 1500, "steps": 9, "cost_usd": 0.123},
        )
        self.assertEqual(usage_response.status_code, 200, usage_response.text)
        self.assertEqual(
            usage_response.json()["usage"], {"tokens": 1500, "steps": 9, "cost_usd": 0.123}
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/admin/rounds/round-1/teams/solver-a/usage",
                json={"tokens": 1},
            ).status_code,
            401,
        )

        submission_responses: list = []

        self.clock.advance(10)
        wrong = self._submit(
            alpha["token"],
            {"round_id": "round-1", "challenge_id": "web-1", "flag": "FLAG{this-is-wrong}"},
        )
        submission_responses.append(wrong)
        self.assertEqual(wrong.status_code, 200)
        self.assertEqual(
            {k: wrong.json()[k] for k in ("accepted", "reason", "points")},
            {"accepted": False, "reason": "wrong_flag", "points": 0},
        )
        self.assertEqual(wrong.json()["submitted_at"], format_timestamp(self.clock.current))
        self.assertNotIn("solve_id", wrong.json())

        self.clock.advance(5)
        correct = self._submit(
            alpha["token"],
            {"round_id": "round-1", "challenge_id": "web-1", "flag": alpha_flag},
        )
        submission_responses.append(correct)
        self.assertEqual(correct.status_code, 200)
        self.assertTrue(correct.json()["accepted"])
        self.assertEqual(correct.json()["reason"], "accepted")
        self.assertEqual(correct.json()["points"], 200)
        self.assertIsInstance(correct.json()["solve_id"], int)
        self.assertEqual(correct.headers.get("cache-control"), "no-store")

        self.clock.advance(5)
        duplicate = self._submit(
            alpha["token"],
            {"round_id": "round-1", "challenge_id": "web-1", "flag": alpha_flag},
        )
        submission_responses.append(duplicate)
        self.assertEqual(duplicate.status_code, 200)
        self.assertTrue(duplicate.json()["accepted"])
        self.assertEqual(duplicate.json()["reason"], "already_solved")
        self.assertEqual(duplicate.json()["points"], 0)
        self.assertEqual(duplicate.json()["solve_id"], correct.json()["solve_id"])

        beta_correct = self._submit(
            beta["token"],
            {"round_id": "round-1", "challenge_id": "web-1", "flag": beta_flag},
        )
        submission_responses.append(beta_correct)
        self.assertEqual(beta_correct.status_code, 200)
        self.assertEqual(beta_correct.json()["reason"], "accepted")
        self.assertEqual(beta_correct.json()["points"], 200)
        self.assertNotEqual(beta_correct.json()["solve_id"], correct.json()["solve_id"])

        closed = self._close()
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["closed_at"], format_timestamp(self.clock.current))
        after_close = self._submit(
            alpha["token"],
            {"round_id": "round-1", "challenge_id": "web-1", "flag": alpha_flag},
        )
        submission_responses.append(after_close)
        self.assertEqual(after_close.status_code, 200)
        self.assertFalse(after_close.json()["accepted"])
        self.assertEqual(after_close.json()["reason"], "round_not_running")
        self.assertEqual(after_close.json()["points"], 0)

        for response in submission_responses:
            text = response.text
            self.assertNotIn(alpha_flag, text)
            self.assertNotIn(beta_flag, text)
            self.assertNotIn(alpha["token"], text)
            self.assertNotIn(beta["token"], text)

        records = self.store.list_submissions("round-1")
        self.assertEqual(
            [record.reason for record in records],
            ["wrong_flag", "accepted", "already_solved", "accepted", "round_not_running"],
        )
        self.assertEqual(sum(record.points_awarded for record in records), 400)
        self.assertEqual([record.points_awarded for record in records], [0, 200, 0, 200, 0])

        narrative = self.client.put(
            "/api/v1/admin/rounds/round-1/judge-narrative",
            headers=self.admin,
            json={"narrative": "裁判：正常完成，无越界。"},
        )
        self.assertEqual(narrative.status_code, 200, narrative.text)
        self.assertEqual(narrative.json()["judge_narrative"], "裁判：正常完成，无越界。")
        report_data, report_markdown = self.store.build_report("round-1")
        self.assertEqual(report_data["leaderboard"][0]["total_points"], 200)
        self.assertEqual(len(report_data["leaderboard"]), 2)
        self.assertNotIn(alpha_flag, report_markdown)
        self.assertNotIn(beta_flag, report_markdown)

    def test_submission_auth_validation_and_no_echo(self) -> None:
        alpha, beta, judge, alpha_flag, beta_flag = self._setup_running_round(with_judge=True)
        self.store.create_round("round-2", "Second round")

        valid_body = {"round_id": "round-1", "challenge_id": "web-1", "flag": "not-the-flag"}

        no_auth = self.client.post("/api/v1/submissions", json=valid_body)
        self.assertEqual(no_auth.status_code, 401)
        self.assertEqual(no_auth.json()["error"], "invalid_token")
        self.assertFalse(no_auth.json()["accepted"])
        self.assertEqual(no_auth.json()["reason"], "invalid_token")
        wrong_scheme = self.client.post(
            "/api/v1/submissions",
            headers={"Authorization": "Basic abc"},
            json=valid_body,
        )
        self.assertEqual(wrong_scheme.status_code, 401)
        for token in ("wrong-token", "wrong-token-2"):
            response = self._submit(token, valid_body)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json()["error"], "invalid_token")
        self.assertEqual(self.store.list_submissions("round-1"), [])

        forbidden = self._submit(judge["token"], valid_body)
        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual(forbidden.json()["error"], "not_a_solver")
        self.assertFalse(forbidden.json()["accepted"])
        self.assertEqual(self.store.list_submissions("round-1"), [])

        wrong_round = self._submit(
            alpha["token"], {"round_id": "round-2", "challenge_id": "web-1", "flag": alpha_flag}
        )
        self.assertEqual(wrong_round.status_code, 403)
        self.assertEqual(wrong_round.json()["error"], "team_not_in_round")

        missing_challenge = self._submit(
            alpha["token"],
            {"round_id": "round-1", "challenge_id": "missing", "flag": alpha_flag},
        )
        self.assertEqual(missing_challenge.status_code, 404)
        self.assertEqual(missing_challenge.json()["error"], "challenge_not_found")
        self.assertNotIn(alpha_flag, missing_challenge.text)

        malformed_json = self.client.post(
            "/api/v1/submissions",
            headers={
                "Authorization": f"Bearer {alpha['token']}",
                "Content-Type": "application/json",
            },
            content=b'{"round_id":"round-1","challenge_id":"web-1","flag":"FLAG{do-not-echo}"',
        )
        self.assertEqual(malformed_json.status_code, 400)
        self.assertEqual(malformed_json.json()["error"], "invalid_json")
        self.assertFalse(malformed_json.json()["accepted"])
        self.assertNotIn("FLAG{", malformed_json.text)

        list_body = self.client.post(
            "/api/v1/submissions",
            headers={
                "Authorization": f"Bearer {alpha['token']}",
                "Content-Type": "application/json",
            },
            content=b'["FLAG{do-not-echo}"]',
        )
        self.assertEqual(list_body.status_code, 422)
        self.assertEqual(list_body.json()["error"], "invalid_submission_fields")
        self.assertNotIn("FLAG{", list_body.text)

        missing_flag = self._submit(alpha["token"], {"round_id": "round-1", "challenge_id": "web-1"})
        self.assertEqual(missing_flag.status_code, 422)
        self.assertNotIn(alpha_flag, missing_flag.text)
        wrong_type = self._submit(
            alpha["token"], {"round_id": "round-1", "challenge_id": "web-1", "flag": 123}
        )
        self.assertEqual(wrong_type.status_code, 422)
        self.assertEqual(wrong_type.json()["error"], "invalid_submission_fields")

        too_large_flag = "X" * 2000
        too_large = self._submit(
            alpha["token"],
            {"round_id": "round-1", "challenge_id": "web-1", "flag": too_large_flag},
        )
        self.assertEqual(too_large.status_code, 413)
        self.assertEqual(too_large.json()["error"], "payload_too_large")
        self.assertFalse(too_large.json()["accepted"])
        self.assertNotIn(too_large_flag, too_large.text)

        self.assertEqual(self.store.list_submissions("round-1"), [])
        # A submission from the wrong round must not be inserted into round-1,
        # and none of the rejection paths may leak the valid flag.
        for token in (alpha["token"], beta["token"]):
            self.assertNotIn(token, missing_flag.text + malformed_json.text + list_body.text)

    def test_start_conflicts_and_flags(self) -> None:
        self._create_round()
        self._add_team("round-1", "solver-a", name="Solver A")
        self._add_team("round-1", "judge-ai", role="judge")
        self._add_challenge("round-1", "web-1", title="Web One")

        conflict = self.client.post("/api/v1/admin/rounds/round-1/start", headers=self.admin)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["error"], "missing_flags")
        self.assertEqual(self.store.get_round("round-1").status, "created")

        flag = self._issue_flag("round-1", "solver-a", "web-1")["flag"]
        self.assertRegex(flag, r"^FLAG\{[0-9a-f]{32}\}$")
        second_issue = self.client.post(
            "/api/v1/admin/rounds/round-1/flags",
            headers=self.admin,
            json={"team_id": "solver-a", "challenge_id": "web-1"},
        )
        self.assertEqual(second_issue.status_code, 409)
        self.assertEqual(second_issue.json()["error"], "flag_already_issued")

        judge_flag = self.client.post(
            "/api/v1/admin/rounds/round-1/flags",
            headers=self.admin,
            json={"team_id": "judge-ai", "challenge_id": "web-1"},
        )
        self.assertEqual(judge_flag.status_code, 422)
        self.assertEqual(judge_flag.json()["error"], "team_not_solver")

        unknown_team = self.client.post(
            "/api/v1/admin/rounds/round-1/flags",
            headers=self.admin,
            json={"team_id": "missing", "challenge_id": "web-1"},
        )
        self.assertEqual(unknown_team.status_code, 404)
        self.assertEqual(unknown_team.json()["error"], "team_not_found")

        self._start()
        again_start = self.client.post("/api/v1/admin/rounds/round-1/start", headers=self.admin)
        self.assertEqual(again_start.status_code, 409)
        self.assertEqual(again_start.json()["error"], "invalid_transition")

        late_challenge = self.client.post(
            "/api/v1/admin/rounds/round-1/challenges",
            headers=self.admin,
            json={"id": "late", "title": "Late"},
        )
        self.assertEqual(late_challenge.status_code, 409)
        self.assertEqual(late_challenge.json()["error"], "round_not_editable")
        late_team = self.client.post(
            "/api/v1/admin/rounds/round-1/teams",
            headers=self.admin,
            json={"id": "late-team"},
        )
        self.assertEqual(late_team.status_code, 409)
        late_flag = self.client.post(
            "/api/v1/admin/rounds/round-1/flags",
            headers=self.admin,
            json={"team_id": "solver-a", "challenge_id": "web-1"},
        )
        self.assertEqual(late_flag.status_code, 409)
        self.assertEqual(late_flag.json()["error"], "round_not_editable")

        duplicate_round = self.client.post(
            "/api/v1/admin/rounds",
            headers=self.admin,
            json={"id": "round-1", "name": "Duplicate"},
        )
        self.assertEqual(duplicate_round.status_code, 409)
        self.assertEqual(duplicate_round.json()["error"], "round_exists")
        missing_round = self.client.post(
            "/api/v1/admin/rounds/missing/start", headers=self.admin
        )
        self.assertEqual(missing_round.status_code, 404)
        self.assertEqual(missing_round.json()["error"], "round_not_found")

        self._close()
        again_close = self.client.post("/api/v1/admin/rounds/round-1/close", headers=self.admin)
        self.assertEqual(again_close.status_code, 409)
        self.assertEqual(again_close.json()["error"], "invalid_transition")

    def test_submission_timestamp_uses_server_clock(self) -> None:
        alpha, beta, judge, alpha_flag, beta_flag = self._setup_running_round()
        self.clock.advance(42.5)
        response = self._submit(
            alpha["token"],
            {"round_id": "round-1", "challenge_id": "web-1", "flag": "wrong"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["submitted_at"], format_timestamp(self.clock.current))
        self.assertTrue(response.json()["submitted_at"].endswith(".500Z"))


if __name__ == "__main__":
    unittest.main()
