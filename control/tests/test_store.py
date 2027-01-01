from __future__ import annotations

import json
import math
import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import FakeClock, PROJECT_ROOT, seed_basic  # noqa: E402

from control.ctfarena_control.errors import (  # noqa: E402
    AuthError,
    ConflictError,
    FlagAlreadyIssuedError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    ValidationError,
)
from control.ctfarena_control.store import Store, format_timestamp, hash_token  # noqa: E402


class StoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.clock = FakeClock()
        self.store = Store(Path(self._tmp.name) / "arena.sqlite3", clock=self.clock)
        self.addCleanup(self.store.close)
        self.db_path = Path(self._tmp.name) / "arena.sqlite3"

    # ------------------------------------------------------------------ helpers

    def _db_rows(self, table: str) -> list[tuple]:
        conn = sqlite3.connect(self.db_path)
        try:
            return conn.execute(f"SELECT * FROM {table}").fetchall()
        finally:
            conn.close()

    def _assert_secret_not_stored(self, secret: str) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            tables = [
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            ]
            for table in tables:
                for row in conn.execute(f"SELECT * FROM {table}").fetchall():
                    for value in row:
                        if isinstance(value, str):
                            self.assertNotIn(secret, value, f"secret leaked into table {table}")
                        elif isinstance(value, (bytes, bytearray)):
                            self.assertNotIn(secret.encode("utf-8"), bytes(value))
        finally:
            conn.close()

    def _started_round(self, points: int = 100):
        team, token, flag = seed_basic(self.store, points=points)
        self.store.start_round("round-1")
        return team, token, flag

    # ------------------------------------------------------------------ flags / tokens

    def test_flag_format_uniqueness_and_hashed_storage(self) -> None:
        team, token, flag = seed_basic(self.store, points=125)
        self.assertRegex(flag, r"^FLAG\{[0-9a-f]{32}\}$")
        self.assertEqual(len(flag), 38)
        self.store.add_team("round-1", "solver-b", name="Solver B")
        other_flag = self.store.issue_flag("round-1", "solver-b", "web-1")
        self.assertRegex(other_flag, r"^FLAG\{[0-9a-f]{32}\}$")
        self.assertNotEqual(flag, other_flag)

        self.assertEqual(team.tokens_used, 0)
        team_json = json.dumps(team.to_dict())
        self.assertNotIn("token_hash", team_json)
        self.assertNotIn(token, team_json)
        token_rows = self._db_rows("teams")
        self.assertTrue(token_rows)
        for row in token_rows:
            for value in row:
                if isinstance(value, str):
                    self.assertNotEqual(value, token)
                    self.assertNotEqual(value, other_flag)
        flag_rows = self._db_rows("flags")
        self.assertEqual(len(flag_rows), 2)
        salts = set()
        for row in flag_rows:
            salt_hex = row[3]
            flag_hash = row[4]
            self.assertEqual(len(salt_hex), 32)
            self.assertEqual(len(flag_hash), 64)
            salts.add(salt_hex)
        self.assertEqual(len(salts), 2)

        conn = sqlite3.connect(self.db_path)
        try:
            stored_hash = conn.execute(
                "SELECT token_hash FROM teams WHERE round_id = ? AND id = ?",
                ("round-1", "solver-a"),
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(stored_hash, hash_token(token))
        self._assert_secret_not_stored(flag)
        self._assert_secret_not_stored(other_flag)
        self._assert_secret_not_stored(token)

    def test_issue_flag_once_rotate_and_non_solver(self) -> None:
        team, token, flag = seed_basic(self.store)
        with self.assertRaises(FlagAlreadyIssuedError) as ctx:
            self.store.issue_flag("round-1", "solver-a", "web-1")
        self.assertEqual(ctx.exception.code, "flag_already_issued")

        self.store.add_team("round-1", "solver-b")
        with self.assertRaises(NotFoundError) as ctx:
            self.store.rotate_flag("round-1", "solver-b", "web-1")
        self.assertEqual(ctx.exception.code, "flag_not_issued")
        self.store.issue_flag("round-1", "solver-b", "web-1")
        _, judge_token = self.store.add_team("round-1", "judge-1", role="judge")
        self.assertTrue(judge_token)

        new_flag = self.store.rotate_flag("round-1", "solver-a", "web-1")
        self.assertNotEqual(new_flag, flag)
        self.assertRegex(new_flag, r"^FLAG\{[0-9a-f]{32}\}$")
        self._assert_secret_not_stored(flag)
        self._assert_secret_not_stored(new_flag)
        self.store.start_round("round-1")
        old_result = self.store.submit_flag(token, "round-1", "web-1", flag)
        self.assertFalse(old_result.accepted)
        self.assertEqual(old_result.reason, "wrong_flag")
        new_result = self.store.submit_flag(token, "round-1", "web-1", new_flag)
        self.assertTrue(new_result.accepted)
        self.assertEqual(new_result.reason, "accepted")
        self.assertEqual(new_result.points, 100)

        # Non-solver teams do not receive flags.
        # Round is already running, so creating another round verifies the role check.
        self.store.create_round("round-2", "Second round")
        self.store.add_team("round-2", "judge-2", role="judge")
        self.store.add_challenge("round-2", "web-1", title="Web")
        with self.assertRaises(ValidationError) as ctx:
            self.store.issue_flag("round-2", "judge-2", "web-1")
        self.assertEqual(ctx.exception.code, "team_not_solver")

    def test_authentication_and_duplicate_teams(self) -> None:
        self.store.create_round("auth-round", "Auth round")
        team, token = self.store.add_team("auth-round", "solver-a")
        self.store.add_challenge("auth-round", "web-1", title="Web")
        self.store.issue_flag("auth-round", "solver-a", "web-1")
        self.assertEqual(team.id, "solver-a")
        self.assertEqual(self.store.authenticate_team(token).id, "solver-a")
        with self.assertRaises(AuthError) as ctx:
            self.store.authenticate_team(token + "x")
        self.assertEqual(ctx.exception.code, "invalid_token")
        with self.assertRaises(AuthError):
            self.store.authenticate_team("")
        with self.assertRaises(ConflictError) as ctx:
            self.store.add_team("auth-round", "solver-a")
        self.assertEqual(ctx.exception.code, "team_exists")

    # ------------------------------------------------------------------ lifecycle

    def test_round_lifecycle_and_start_validation(self) -> None:
        self.store.create_round("empty-1", "Empty one")
        with self.assertRaises(ConflictError) as ctx:
            self.store.start_round("empty-1")
        self.assertEqual(ctx.exception.code, "no_solver_teams")
        self.store.create_round("empty-2", "Empty two")
        self.store.add_team("empty-2", "judge", role="judge")
        with self.assertRaises(ConflictError) as ctx:
            self.store.start_round("empty-2")
        self.assertEqual(ctx.exception.code, "no_solver_teams")

        team, token, flag = seed_basic(self.store)
        self.store.add_team("round-1", "judge-1", role="judge")
        self.store.add_team("round-1", "setter-1", role="setter")
        self.store.create_round("no-chal", "No challenge round")
        self.store.add_team("no-chal", "solver-z")
        with self.assertRaises(ConflictError) as ctx:
            self.store.start_round("no-chal")
        self.assertEqual(ctx.exception.code, "no_challenges")

        self.store.create_round("missing-flags", "Missing flags")
        self.store.add_team("missing-flags", "solver-z")
        self.store.add_challenge("missing-flags", "web-1", title="Web")
        self.store.add_challenge("missing-flags", "crypto-1", title="Crypto")
        self.store.issue_flag("missing-flags", "solver-z", "web-1")
        with self.assertRaises(ConflictError) as ctx:
            self.store.start_round("missing-flags")
        self.assertEqual(ctx.exception.code, "missing_flags")
        self.assertIn("solver-z/crypto-1", str(ctx.exception))

        self.assertEqual(self.store.get_round("round-1").status, "created")
        started_at = format_timestamp(self.clock.current)
        running = self.store.start_round("round-1")
        self.assertEqual(running.status, "running")
        self.assertEqual(running.started_at, started_at)
        self.assertIsNone(running.closed_at)
        with self.assertRaises(InvalidStateError):
            self.store.start_round("round-1")
        with self.assertRaises(InvalidStateError):
            self.store.add_team("round-1", "late-solver")
        with self.assertRaises(InvalidStateError):
            self.store.add_challenge("round-1", "late-challenge", title="Late")
        with self.assertRaises(InvalidStateError):
            self.store.issue_flag("round-1", "solver-a", "web-1")
        with self.assertRaises(InvalidStateError):
            self.store.rotate_flag("round-1", "solver-a", "web-1")

        self.clock.advance(10)
        closed = self.store.close_round("round-1")
        self.assertEqual(closed.status, "closed")
        self.assertEqual(closed.closed_at, format_timestamp(self.clock.current))
        with self.assertRaises(InvalidStateError):
            self.store.close_round("round-1")
        with self.assertRaises(NotFoundError):
            self.store.start_round("does-not-exist")

    # ------------------------------------------------------------------ submissions

    def test_submission_wrong_correct_duplicate_and_timestamps(self) -> None:
        _, token, flag = seed_basic(self.store, points=175)
        self.store.start_round("round-1")

        self.clock.advance(20)
        wrong = self.store.submit_flag(token, "round-1", "web-1", "FLAG{definitely-wrong}")
        self.assertFalse(wrong.accepted)
        self.assertEqual(wrong.reason, "wrong_flag")
        self.assertEqual(wrong.points, 0)
        self.assertIsNone(wrong.solve_id)
        self.assertEqual(wrong.submitted_at, format_timestamp(self.clock.current))
        self.assertNotIn("FLAG{", json.dumps(wrong.to_dict()))

        self.clock.advance(5)
        first = self.store.submit_flag(token, "round-1", "web-1", flag)
        self.assertTrue(first.accepted)
        self.assertEqual(first.reason, "accepted")
        self.assertEqual(first.points, 175)
        self.assertIsInstance(first.solve_id, int)
        first_submitted_at = format_timestamp(self.clock.current)
        self.assertEqual(first.submitted_at, first_submitted_at)
        self.assertNotIn(flag, json.dumps(first.to_dict()))

        self.clock.advance(5)
        duplicate = self.store.submit_flag(token, "round-1", "web-1", flag)
        self.assertTrue(duplicate.accepted)
        self.assertEqual(duplicate.reason, "already_solved")
        self.assertEqual(duplicate.points, 0)
        self.assertEqual(duplicate.solve_id, first.solve_id)
        self.assertEqual(duplicate.submitted_at, format_timestamp(self.clock.current))
        self.assertNotEqual(duplicate.submitted_at, first.submitted_at)

        records = self.store.list_submissions("round-1")
        self.assertEqual([record.reason for record in records], ["wrong_flag", "accepted", "already_solved"])
        self.assertEqual([record.points_awarded for record in records], [0, 175, 0])
        self.assertEqual(sum(record.points_awarded for record in records), 175)
        self.assertEqual(sum(1 for record in records if record.reason == "accepted"), 1)
        self._assert_secret_not_stored(flag)
        self._assert_secret_not_stored("FLAG{definitely-wrong}")

    def test_submission_preconditions_and_audit(self) -> None:
        _, token, flag = seed_basic(self.store)
        self.store.create_round("round-2", "Second round")

        with self.assertRaises(AuthError):
            self.store.submit_flag("not-a-token", "round-1", "web-1", flag)
        with self.assertRaises(ForbiddenError) as ctx:
            self.store.submit_flag(token, "round-2", "web-1", flag)
        self.assertEqual(ctx.exception.code, "team_not_in_round")
        with self.assertRaises(NotFoundError):
            self.store.submit_flag(token, "round-1", "missing-challenge", flag)
        with self.assertRaises(ValidationError) as ctx:
            self.store.submit_flag(token, "round-1", "web-1", "")
        self.assertEqual(ctx.exception.code, "invalid_flag")
        with self.assertRaises(ValidationError) as ctx:
            self.store.submit_flag(token, "bad id!", "web-1", flag)
        self.assertEqual(ctx.exception.code, "invalid_id")
        self.assertEqual(self.store.list_submissions("round-1"), [])

        _, judge_token = self.store.add_team("round-1", "judge-1", role="judge")
        with self.assertRaises(ForbiddenError) as ctx:
            self.store.submit_flag(judge_token, "round-1", "web-1", flag)
        self.assertEqual(ctx.exception.code, "not_a_solver")
        self.assertEqual(self.store.list_submissions("round-1"), [])

        # Before start: authenticated and recorded, but no points.
        before = self.store.submit_flag(token, "round-1", "web-1", flag)
        self.assertFalse(before.accepted)
        self.assertEqual(before.reason, "round_not_running")
        self.assertEqual(before.points, 0)
        self.assertIsNone(before.solve_id)

        self.store.start_round("round-1")
        after_start = self.store.submit_flag(token, "round-1", "web-1", flag)
        self.assertTrue(after_start.accepted)
        self.store.close_round("round-1")
        after_close = self.store.submit_flag(token, "round-1", "web-1", flag)
        self.assertFalse(after_close.accepted)
        self.assertEqual(after_close.reason, "round_not_running")
        self.assertEqual(after_close.points, 0)
        records = self.store.list_submissions("round-1")
        self.assertEqual(
            [record.reason for record in records],
            ["round_not_running", "accepted", "round_not_running"],
        )
        self.assertEqual(sum(record.points_awarded for record in records), 100)
        self._assert_secret_not_stored(flag)

    def test_concurrent_correct_submissions_award_once(self) -> None:
        _, token, flag = seed_basic(self.store, points=100)
        self.store.start_round("round-1")

        def submit_once(_: int):
            return self.store.submit_flag(token, "round-1", "web-1", flag)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(submit_once, range(8)))
        reasons = [result.reason for result in results]
        self.assertEqual(reasons.count("accepted"), 1)
        self.assertEqual(reasons.count("already_solved"), 7)
        self.assertTrue(all(result.accepted for result in results))
        self.assertEqual(sum(result.points for result in results), 100)
        records = self.store.list_submissions("round-1")
        self.assertEqual(len(records), 8)
        self.assertEqual(sum(1 for record in records if record.reason == "accepted"), 1)
        self.assertEqual(sum(record.points_awarded for record in records), 100)

    # ------------------------------------------------------------------ usage / metadata

    def test_usage_accounting_and_validation(self) -> None:
        seed_basic(self.store)
        first = self.store.add_usage("round-1", "solver-a", tokens=50, steps=2, cost_usd=0.125)
        self.assertEqual(first.tokens_used, 50)
        self.assertEqual(first.steps_used, 2)
        self.assertAlmostEqual(first.cost_usd, 0.125)
        second = self.store.add_usage("round-1", "solver-a", tokens=10, steps=1, cost_usd=0.25)
        self.assertEqual(second.tokens_used, 60)
        self.assertEqual(second.steps_used, 3)
        self.assertAlmostEqual(second.cost_usd, 0.375)
        self.assertEqual(
            second.to_dict()["usage"],
            {"tokens": 60, "steps": 3, "cost_usd": 0.375},
        )
        with self.assertRaises(ValidationError):
            self.store.add_usage("round-1", "solver-a", tokens=-1)
        with self.assertRaises(ValidationError):
            self.store.add_usage("round-1", "solver-a", steps=True)  # bool is not an int here
        with self.assertRaises(ValidationError):
            self.store.add_usage("round-1", "solver-a", cost_usd=math.inf)
        with self.assertRaises(ValidationError):
            self.store.add_usage("round-1", "solver-a", cost_usd=-0.1)
        with self.assertRaises(NotFoundError):
            self.store.add_usage("round-1", "missing-team", tokens=1)

    def test_judge_narrative(self) -> None:
        seed_basic(self.store)
        updated = self.store.set_judge_narrative("round-1", "裁判意见：题目有效。")
        self.assertEqual(updated.judge_narrative, "裁判意见：题目有效。")
        self.assertEqual(self.store.get_round("round-1").judge_narrative, "裁判意见：题目有效。")
        cleared = self.store.set_judge_narrative("round-1", None)
        self.assertIsNone(cleared.judge_narrative)
        with self.assertRaises(ValidationError):
            self.store.set_judge_narrative("round-1", "x" * 100_001)
        with self.assertRaises(NotFoundError):
            self.store.set_judge_narrative("missing", "x")

    def test_input_validation_and_duplicates(self) -> None:
        with self.assertRaises(ValidationError):
            self.store.create_round("bad id!", "Test")
        with self.assertRaises(ValidationError):
            self.store.create_round("valid-id", "   ")
        with self.assertRaises(ValidationError):
            self.store.create_round("valid-id-2", "Test", mode="weird")
        with self.assertRaises(ValidationError):
            self.store.create_round("valid-id-3", "Test", setter_metadata={"bad": object()})
        with self.assertRaises(ValidationError):
            self.store.create_round("valid-id-4", "Test", setter_metadata=["not", "dict"])
        with self.assertRaises(ValidationError):
            self.store.create_round("meta-too-big", "Test", setter_metadata={"x": "y" * 70_000})

        created = self.store.create_round("round-1", "Test", setter_metadata={"a": 1})
        self.assertEqual(created.status, "created")
        self.assertEqual(created.setter_metadata, {"a": 1})
        with self.assertRaises(ConflictError) as ctx:
            self.store.create_round("round-1", "Again")
        self.assertEqual(ctx.exception.code, "round_exists")
        with self.assertRaises(ValidationError):
            self.store.add_team("round-1", "bad id!")
        with self.assertRaises(ValidationError):
            self.store.add_team("round-1", "team-1", role="boss")
        with self.assertRaises(ValidationError):
            self.store.add_team("round-1", "team-1", max_tokens=0)
        with self.assertRaises(NotFoundError):
            self.store.add_team("missing-round", "team-1")
        team, _ = self.store.add_team("round-1", "solver-1")
        self.assertEqual(team.id, "solver-1")
        with self.assertRaises(ConflictError):
            self.store.add_team("round-1", "solver-1")
        with self.assertRaises(ValidationError):
            self.store.add_challenge("round-1", "chal-1", title="Chal", points=0)
        with self.assertRaises(ValidationError):
            self.store.add_challenge("round-1", "chal-1", title="Chal", category=123)  # type: ignore[arg-type]
        self.store.add_challenge("round-1", "chal-1", title="Chal")
        with self.assertRaises(ConflictError):
            self.store.add_challenge("round-1", "chal-1", title="Chal again")
        with self.assertRaises(NotFoundError):
            self.store.get_round("missing")
        with self.assertRaises(NotFoundError):
            self.store.get_team("round-1", "missing")
        with self.assertRaises(NotFoundError):
            self.store.get_challenge("round-1", "missing")
        self.assertEqual(team.max_wall_seconds, 3600)
        self.assertEqual(team.max_tokens, 200_000)
        self.assertEqual(team.max_steps, 100)
        self.assertEqual(len(self.store.list_teams("round-1")), 1)
        self.assertEqual(len(self.store.list_challenges("round-1")), 1)
        self.assertEqual(self.store.get_round("round-1").id, "round-1")

    def test_memory_database(self) -> None:
        store = Store(":memory:", clock=FakeClock())
        self.addCleanup(store.close)
        _, token, flag = seed_basic(store)
        store.start_round("round-1")
        result = store.submit_flag(token, "round-1", "web-1", flag)
        self.assertTrue(result.accepted)


if __name__ == "__main__":
    unittest.main()
