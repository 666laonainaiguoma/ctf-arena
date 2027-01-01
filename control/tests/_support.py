"""Shared test helpers (not a test module)."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from control.ctfarena_control.store import Store  # noqa: E402


class FakeClock:
    def __init__(self, start: datetime | None = None) -> None:
        self.current = start or datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current = self.current + timedelta(seconds=seconds)


def seed_basic(store: Store, round_id: str = "round-1", points: int = 100):
    store.create_round(
        round_id,
        "Test round",
        setter_metadata={"setter": "test-setter", "difficulty": "easy"},
    )
    team, token = store.add_team(round_id, "solver-a", name="Solver A")
    store.add_challenge(round_id, "web-1", title="Web One", points=points, category="web")
    flag = store.issue_flag(round_id, "solver-a", "web-1")
    return team, token, flag

