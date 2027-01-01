"""SQLite-backed per-team request, token, and wall-clock budgets."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .config import BudgetLimits


class BudgetLedger:
    """Persistent budget ledger.

    A request is reserved immediately before it is forwarded upstream. Malformed
    requests, authentication failures, model-allowlist denials and missing
    upstream API keys do not consume a request. The wall clock starts at the
    first forwarded request for the team.
    """

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _initialize(self) -> None:
        with self._lock:
            connection = self._connect()
            try:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS team_usage (
                        team_id TEXT PRIMARY KEY,
                        first_request_at REAL,
                        request_count INTEGER NOT NULL DEFAULT 0,
                        prompt_tokens INTEGER NOT NULL DEFAULT 0,
                        completion_tokens INTEGER NOT NULL DEFAULT 0,
                        total_tokens INTEGER NOT NULL DEFAULT 0,
                        last_request_at REAL
                    )
                    """
                )
            finally:
                connection.close()

    def check_and_reserve(
        self,
        team_id: str,
        limits: BudgetLimits,
        now: float | None = None,
    ) -> tuple[bool, str | None, dict[str, Any] | None]:
        """Check limits and consume one request slot, atomically.

        Returns (allowed, exceeded_limit_name, details). When allowed is False,
        nothing is changed.
        """

        current_time = time.time() if now is None else float(now)
        with self._lock:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT first_request_at, request_count, total_tokens FROM team_usage WHERE team_id = ?",
                    (team_id,),
                ).fetchone()
                if row is None:
                    first_request_at: float | None = None
                    request_count = 0
                    total_tokens = 0
                else:
                    first_request_at = row[0]
                    request_count = int(row[1])
                    total_tokens = int(row[2])

                exceeded: str | None = None
                details: dict[str, Any] | None = None
                if request_count >= limits.max_requests:
                    exceeded = "max_requests"
                    details = {"limit": limits.max_requests, "used": request_count}
                elif total_tokens >= limits.max_total_tokens:
                    exceeded = "max_total_tokens"
                    details = {"limit": limits.max_total_tokens, "used": total_tokens}
                elif first_request_at is not None and current_time - first_request_at >= limits.max_wall_seconds:
                    exceeded = "max_wall_seconds"
                    details = {
                        "limit": limits.max_wall_seconds,
                        "used_seconds": round(max(0.0, current_time - first_request_at), 3),
                    }

                if exceeded is not None:
                    connection.execute("ROLLBACK")
                    return False, exceeded, details

                if first_request_at is None:
                    first_request_at = current_time
                connection.execute(
                    """
                    INSERT INTO team_usage (
                        team_id, first_request_at, request_count, last_request_at
                    ) VALUES (?, ?, 1, ?)
                    ON CONFLICT(team_id) DO UPDATE SET
                        first_request_at = COALESCE(team_usage.first_request_at, excluded.first_request_at),
                        request_count = team_usage.request_count + 1,
                        last_request_at = excluded.last_request_at
                    """,
                    (team_id, first_request_at, current_time),
                )
                connection.execute("COMMIT")
                return True, None, None
            except Exception:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                connection.close()

    def add_usage(self, team_id: str, usage: dict[str, Any]) -> None:
        prompt_tokens = max(0, int(usage.get("prompt_tokens", 0)))
        completion_tokens = max(0, int(usage.get("completion_tokens", 0)))
        total_tokens = max(0, int(usage.get("total_tokens", prompt_tokens + completion_tokens)))
        with self._lock:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    INSERT INTO team_usage (
                        team_id, prompt_tokens, completion_tokens, total_tokens
                    ) VALUES (?, ?, ?, ?)
                    ON CONFLICT(team_id) DO UPDATE SET
                        prompt_tokens = team_usage.prompt_tokens + excluded.prompt_tokens,
                        completion_tokens = team_usage.completion_tokens + excluded.completion_tokens,
                        total_tokens = team_usage.total_tokens + excluded.total_tokens
                    """,
                    (team_id, prompt_tokens, completion_tokens, total_tokens),
                )
                connection.execute("COMMIT")
            except Exception:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                connection.close()

    def get_usage(self, team_id: str) -> dict[str, Any]:
        with self._lock:
            connection = self._connect()
            try:
                row = connection.execute(
                    """
                    SELECT first_request_at, request_count, prompt_tokens,
                           completion_tokens, total_tokens, last_request_at
                    FROM team_usage WHERE team_id = ?
                    """,
                    (team_id,),
                ).fetchone()
            finally:
                connection.close()
        if row is None:
            return {
                "first_request_at": None,
                "request_count": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "last_request_at": None,
            }
        return {
            "first_request_at": row[0],
            "request_count": row[1],
            "prompt_tokens": row[2],
            "completion_tokens": row[3],
            "total_tokens": row[4],
            "last_request_at": row[5],
        }

