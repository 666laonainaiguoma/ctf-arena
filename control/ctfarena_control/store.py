"""SQLite-backed state store for the CTF Arena control plane.

Security invariants:

* Flag plaintext is returned exactly once by :meth:`issue_flag` and is never
  written to the database. Only a random salt and a salted SHA-256 hash are
  persisted.
* Team bearer tokens are returned exactly once by :meth:`add_team`. Only their
  SHA-256 hashes are persisted.
* Submission rows contain no flag material at all, not even a hash.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from .errors import (
    ArenaError,
    AuthError,
    ConflictError,
    FlagAlreadyIssuedError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    ValidationError,
)
from .models import (
    MODES,
    ROLES,
    Challenge,
    Round,
    SubmissionRecord,
    SubmissionResult,
    Team,
)

DEFAULT_MAX_WALL_SECONDS = 3600
DEFAULT_MAX_TOKENS = 200_000
DEFAULT_MAX_STEPS = 100
MAX_SUBMITTED_FLAG_CHARS = 4096
MAX_SETTER_METADATA_BYTES = 65_536
MAX_JUDGE_NARRATIVE_CHARS = 100_000

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_timestamp(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def format_timestamp(value: datetime) -> str:
    """Canonical UTC timestamp used in the database and API."""
    return normalize_timestamp(value).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_timestamp(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return normalize_timestamp(value)


def hash_token(token: str) -> str:
    return hashlib.sha256(("ctfarena-team-token-v1|" + token).encode("utf-8")).hexdigest()


def _hash_flag(salt_hex: str, flag: str) -> str:
    salt = bytes.fromhex(salt_hex)
    return hashlib.sha256(b"ctfarena-flag-v1|" + salt + b"|" + flag.encode("utf-8")).hexdigest()


def _generate_flag() -> str:
    # 16 random bytes -> 32 lowercase hex characters -> 128 bits of entropy.
    return "FLAG{" + secrets.token_hex(16) + "}"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS rounds (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('challenge_authoring', 'adversarial_trap')),
    status TEXT NOT NULL CHECK (status IN ('created', 'running', 'closed')),
    created_at TEXT NOT NULL,
    started_at TEXT,
    closed_at TEXT,
    setter_metadata TEXT NOT NULL DEFAULT '{}',
    judge_narrative TEXT
);

CREATE TABLE IF NOT EXISTS teams (
    round_id TEXT NOT NULL REFERENCES rounds(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('solver', 'setter', 'judge')),
    token_hash TEXT NOT NULL UNIQUE,
    max_wall_seconds INTEGER NOT NULL CHECK (max_wall_seconds > 0),
    max_tokens INTEGER NOT NULL CHECK (max_tokens > 0),
    max_steps INTEGER NOT NULL CHECK (max_steps > 0),
    tokens_used INTEGER NOT NULL DEFAULT 0 CHECK (tokens_used >= 0),
    steps_used INTEGER NOT NULL DEFAULT 0 CHECK (steps_used >= 0),
    cost_usd REAL NOT NULL DEFAULT 0.0 CHECK (cost_usd >= 0),
    created_at TEXT NOT NULL,
    PRIMARY KEY (round_id, id)
);

CREATE INDEX IF NOT EXISTS idx_teams_token_hash ON teams(token_hash);

CREATE TABLE IF NOT EXISTS challenges (
    round_id TEXT NOT NULL REFERENCES rounds(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    title TEXT NOT NULL,
    category TEXT,
    description TEXT,
    points INTEGER NOT NULL CHECK (points > 0),
    created_at TEXT NOT NULL,
    PRIMARY KEY (round_id, id)
);

CREATE TABLE IF NOT EXISTS flags (
    round_id TEXT NOT NULL,
    team_id TEXT NOT NULL,
    challenge_id TEXT NOT NULL,
    salt TEXT NOT NULL,
    flag_hash TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    PRIMARY KEY (round_id, team_id, challenge_id),
    FOREIGN KEY (round_id, team_id) REFERENCES teams(round_id, id) ON DELETE CASCADE,
    FOREIGN KEY (round_id, challenge_id) REFERENCES challenges(round_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id TEXT NOT NULL REFERENCES rounds(id) ON DELETE CASCADE,
    team_id TEXT NOT NULL,
    challenge_id TEXT NOT NULL,
    submitted_at TEXT NOT NULL,
    accepted INTEGER NOT NULL CHECK (accepted IN (0, 1)),
    reason TEXT NOT NULL,
    points_awarded INTEGER NOT NULL DEFAULT 0 CHECK (points_awarded >= 0)
);

CREATE INDEX IF NOT EXISTS idx_submissions_round
    ON submissions(round_id, team_id, challenge_id);

CREATE UNIQUE INDEX IF NOT EXISTS idx_one_awarded_solve
    ON submissions(round_id, team_id, challenge_id)
    WHERE reason = 'accepted';
"""


def _require_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise ValidationError(
            "invalid_id",
            f"{field} must be 1-64 characters of letters, digits, '_', '.', '-' and start with a letter or digit",
        )
    return value


def _require_text(value: Any, field: str, *, max_length: int) -> str:
    if not isinstance(value, str):
        raise ValidationError("invalid_text", f"{field} must be a string")
    cleaned = value.strip()
    if not cleaned:
        raise ValidationError("invalid_text", f"{field} must not be empty")
    if len(cleaned) > max_length:
        raise ValidationError("invalid_text", f"{field} must be at most {max_length} characters")
    return cleaned


def _optional_text(value: Any, field: str, *, max_length: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError("invalid_text", f"{field} must be a string or null")
    if len(value) > max_length:
        raise ValidationError("invalid_text", f"{field} must be at most {max_length} characters")
    return value


def _require_positive_int(value: Any, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValidationError("invalid_integer", f"{field} must be a positive integer")
    return value


def _require_nonnegative_int(value: Any, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValidationError("invalid_integer", f"{field} must be a non-negative integer")
    return value


class Store:
    """Thread-safe, single-process control-plane store.

    ``db_path`` may be a file path or ``":memory:"``. ``clock`` exists for
    deterministic tests; production callers should omit it.
    """

    def __init__(self, db_path: str | Path, *, clock: Clock | None = None) -> None:
        raw_path = str(db_path)
        if raw_path != ":memory:":
            Path(raw_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self.db_path = raw_path
        self._clock = clock or utc_now
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self.db_path,
            timeout=15.0,
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA busy_timeout = 15000")
        if raw_path != ":memory:":
            try:
                self._conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.DatabaseError:
                pass
        with self._lock:
            self._conn.executescript(_SCHEMA)

    # ------------------------------------------------------------------ lifecycle

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    @contextmanager
    def _write(self) -> Iterator[None]:
        # Callers must not nest transactions. All public writers acquire this
        # context exactly once.
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def now(self) -> datetime:
        """Current time as an aware UTC datetime from the injected clock."""
        return normalize_timestamp(self._clock())

    def _now_text(self) -> str:
        return format_timestamp(self.now())

    # ------------------------------------------------------------------ row helpers

    @staticmethod
    def _round_from_row(row: sqlite3.Row) -> Round:
        try:
            metadata = json.loads(row["setter_metadata"])
            if not isinstance(metadata, dict):
                metadata = {}
        except (TypeError, ValueError):
            metadata = {}
        return Round(
            id=row["id"],
            name=row["name"],
            mode=row["mode"],
            status=row["status"],
            created_at=row["created_at"],
            started_at=row["started_at"],
            closed_at=row["closed_at"],
            setter_metadata=metadata,
            judge_narrative=row["judge_narrative"],
        )

    @staticmethod
    def _team_from_row(row: sqlite3.Row) -> Team:
        return Team(
            round_id=row["round_id"],
            id=row["id"],
            name=row["name"],
            role=row["role"],
            max_wall_seconds=int(row["max_wall_seconds"]),
            max_tokens=int(row["max_tokens"]),
            max_steps=int(row["max_steps"]),
            tokens_used=int(row["tokens_used"]),
            steps_used=int(row["steps_used"]),
            cost_usd=float(row["cost_usd"]),
            created_at=row["created_at"],
        )

    @staticmethod
    def _challenge_from_row(row: sqlite3.Row) -> Challenge:
        return Challenge(
            round_id=row["round_id"],
            id=row["id"],
            title=row["title"],
            category=row["category"],
            description=row["description"],
            points=int(row["points"]),
            created_at=row["created_at"],
        )

    @staticmethod
    def _submission_from_row(row: sqlite3.Row) -> SubmissionRecord:
        return SubmissionRecord(
            id=int(row["id"]),
            round_id=row["round_id"],
            team_id=row["team_id"],
            challenge_id=row["challenge_id"],
            submitted_at=row["submitted_at"],
            accepted=bool(row["accepted"]),
            reason=row["reason"],
            points_awarded=int(row["points_awarded"]),
        )

    def _get_round_row(self, round_id: str) -> sqlite3.Row:
        row = self._conn.execute("SELECT * FROM rounds WHERE id = ?", (round_id,)).fetchone()
        if row is None:
            raise NotFoundError("round_not_found", f"Round '{round_id}' was not found")
        return row

    def _get_team_row(self, round_id: str, team_id: str) -> sqlite3.Row:
        row = self._conn.execute(
            "SELECT * FROM teams WHERE round_id = ? AND id = ?", (round_id, team_id)
        ).fetchone()
        if row is None:
            raise NotFoundError("team_not_found", f"Team '{team_id}' was not found in round '{round_id}'")
        return row

    def _get_challenge_row(self, round_id: str, challenge_id: str) -> sqlite3.Row:
        row = self._conn.execute(
            "SELECT * FROM challenges WHERE round_id = ? AND id = ?", (round_id, challenge_id)
        ).fetchone()
        if row is None:
            raise NotFoundError(
                "challenge_not_found",
                f"Challenge '{challenge_id}' was not found in round '{round_id}'",
            )
        return row

    # ------------------------------------------------------------------ setup / reads

    def create_round(
        self,
        round_id: str,
        name: str,
        *,
        mode: str = "challenge_authoring",
        setter_metadata: dict[str, Any] | None = None,
    ) -> Round:
        round_id = _require_id(round_id, "round_id")
        name = _require_text(name, "name", max_length=200)
        if mode not in MODES:
            raise ValidationError("invalid_mode", f"mode must be one of: {', '.join(MODES)}")
        if setter_metadata is None:
            setter_metadata = {}
        if not isinstance(setter_metadata, dict):
            raise ValidationError("invalid_setter_metadata", "setter_metadata must be a JSON object")
        try:
            metadata_json = json.dumps(
                setter_metadata, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                "invalid_setter_metadata", "setter_metadata must be JSON-serializable"
            ) from exc
        if len(metadata_json.encode("utf-8")) > MAX_SETTER_METADATA_BYTES:
            raise ValidationError(
                "setter_metadata_too_large",
                f"setter_metadata must be at most {MAX_SETTER_METADATA_BYTES} UTF-8 bytes",
            )
        stored_metadata = json.loads(metadata_json)
        created_at = self._now_text()
        with self._write():
            try:
                self._conn.execute(
                    "INSERT INTO rounds (id, name, mode, status, created_at, setter_metadata) "
                    "VALUES (?, ?, ?, 'created', ?, ?)",
                    (round_id, name, mode, created_at, metadata_json),
                )
            except sqlite3.IntegrityError as exc:
                raise ConflictError("round_exists", f"Round '{round_id}' already exists") from exc
        return Round(
            id=round_id,
            name=name,
            mode=mode,
            status="created",
            created_at=created_at,
            started_at=None,
            closed_at=None,
            setter_metadata=stored_metadata,
            judge_narrative=None,
        )

    def add_team(
        self,
        round_id: str,
        team_id: str,
        *,
        name: str | None = None,
        role: str = "solver",
        max_wall_seconds: int = DEFAULT_MAX_WALL_SECONDS,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        max_steps: int = DEFAULT_MAX_STEPS,
    ) -> tuple[Team, str]:
        """Create a team and return ``(team, bearer_token)``.

        The plaintext token is returned only here; only its hash is stored.
        """
        round_id = _require_id(round_id, "round_id")
        team_id = _require_id(team_id, "team_id")
        if role not in ROLES:
            raise ValidationError("invalid_role", f"role must be one of: {', '.join(ROLES)}")
        team_name = team_id if name is None else _require_text(name, "name", max_length=200)
        max_wall_seconds = _require_positive_int(max_wall_seconds, "max_wall_seconds")
        max_tokens = _require_positive_int(max_tokens, "max_tokens")
        max_steps = _require_positive_int(max_steps, "max_steps")
        token = secrets.token_urlsafe(32)
        token_hash = hash_token(token)
        created_at = self._now_text()
        with self._write():
            round_row = self._get_round_row(round_id)
            if round_row["status"] != "created":
                raise InvalidStateError(
                    "round_not_editable",
                    "Teams can only be added while the round is in 'created' state",
                )
            try:
                self._conn.execute(
                    "INSERT INTO teams (round_id, id, name, role, token_hash, max_wall_seconds, "
                    "max_tokens, max_steps, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        round_id,
                        team_id,
                        team_name,
                        role,
                        token_hash,
                        max_wall_seconds,
                        max_tokens,
                        max_steps,
                        created_at,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ConflictError("team_exists", f"Team '{team_id}' already exists in round '{round_id}'") from exc
        team = Team(
            round_id=round_id,
            id=team_id,
            name=team_name,
            role=role,
            max_wall_seconds=max_wall_seconds,
            max_tokens=max_tokens,
            max_steps=max_steps,
            tokens_used=0,
            steps_used=0,
            cost_usd=0.0,
            created_at=created_at,
        )
        return team, token

    def add_challenge(
        self,
        round_id: str,
        challenge_id: str,
        *,
        title: str,
        points: int = 100,
        category: str | None = None,
        description: str | None = None,
    ) -> Challenge:
        round_id = _require_id(round_id, "round_id")
        challenge_id = _require_id(challenge_id, "challenge_id")
        title = _require_text(title, "title", max_length=300)
        points = _require_positive_int(points, "points")
        if category is not None:
            category = category.strip() if isinstance(category, str) else category
            if not isinstance(category, str):
                raise ValidationError("invalid_text", "category must be a string or null")
            if len(category) > 64:
                raise ValidationError("invalid_text", "category must be at most 64 characters")
            if category == "":
                category = None
        description = _optional_text(description, "description", max_length=10_000)
        created_at = self._now_text()
        with self._write():
            round_row = self._get_round_row(round_id)
            if round_row["status"] != "created":
                raise InvalidStateError(
                    "round_not_editable",
                    "Challenges can only be added while the round is in 'created' state",
                )
            try:
                self._conn.execute(
                    "INSERT INTO challenges (round_id, id, title, category, description, points, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (round_id, challenge_id, title, category, description, points, created_at),
                )
            except sqlite3.IntegrityError as exc:
                raise ConflictError(
                    "challenge_exists",
                    f"Challenge '{challenge_id}' already exists in round '{round_id}'",
                ) from exc
        return Challenge(
            round_id=round_id,
            id=challenge_id,
            title=title,
            category=category,
            description=description,
            points=points,
            created_at=created_at,
        )

    def get_round(self, round_id: str) -> Round:
        round_id = _require_id(round_id, "round_id")
        with self._lock:
            return self._round_from_row(self._get_round_row(round_id))

    def get_team(self, round_id: str, team_id: str) -> Team:
        round_id = _require_id(round_id, "round_id")
        team_id = _require_id(team_id, "team_id")
        with self._lock:
            return self._team_from_row(self._get_team_row(round_id, team_id))

    def get_challenge(self, round_id: str, challenge_id: str) -> Challenge:
        round_id = _require_id(round_id, "round_id")
        challenge_id = _require_id(challenge_id, "challenge_id")
        with self._lock:
            return self._challenge_from_row(self._get_challenge_row(round_id, challenge_id))

    def list_teams(self, round_id: str) -> list[Team]:
        round_id = _require_id(round_id, "round_id")
        with self._lock:
            self._get_round_row(round_id)
            rows = self._conn.execute(
                "SELECT * FROM teams WHERE round_id = ? ORDER BY id", (round_id,)
            ).fetchall()
            return [self._team_from_row(row) for row in rows]

    def list_challenges(self, round_id: str) -> list[Challenge]:
        round_id = _require_id(round_id, "round_id")
        with self._lock:
            self._get_round_row(round_id)
            rows = self._conn.execute(
                "SELECT * FROM challenges WHERE round_id = ? ORDER BY id", (round_id,)
            ).fetchall()
            return [self._challenge_from_row(row) for row in rows]

    def list_submissions(self, round_id: str) -> list[SubmissionRecord]:
        round_id = _require_id(round_id, "round_id")
        with self._lock:
            self._get_round_row(round_id)
            rows = self._conn.execute(
                "SELECT * FROM submissions WHERE round_id = ? ORDER BY id", (round_id,)
            ).fetchall()
            return [self._submission_from_row(row) for row in rows]

    # ------------------------------------------------------------------ flags

    def issue_flag(self, round_id: str, team_id: str, challenge_id: str) -> str:
        """Issue a per-team, per-challenge flag and return plaintext once."""
        return self._issue_flag(round_id, team_id, challenge_id, rotate=False)

    def rotate_flag(self, round_id: str, team_id: str, challenge_id: str) -> str:
        """Replace an already-issued flag (allowed only before round start)."""
        return self._issue_flag(round_id, team_id, challenge_id, rotate=True)

    def _issue_flag(self, round_id: str, team_id: str, challenge_id: str, *, rotate: bool) -> str:
        round_id = _require_id(round_id, "round_id")
        team_id = _require_id(team_id, "team_id")
        challenge_id = _require_id(challenge_id, "challenge_id")
        with self._write():
            round_row = self._get_round_row(round_id)
            if round_row["status"] != "created":
                raise InvalidStateError(
                    "round_not_editable",
                    "Flags can only be issued or rotated while the round is in 'created' state",
                )
            team_row = self._get_team_row(round_id, team_id)
            if team_row["role"] != "solver":
                raise ValidationError(
                    "team_not_solver", "Flags are issued only to solver teams"
                )
            self._get_challenge_row(round_id, challenge_id)
            existing = self._conn.execute(
                "SELECT issued_at FROM flags WHERE round_id = ? AND team_id = ? AND challenge_id = ?",
                (round_id, team_id, challenge_id),
            ).fetchone()
            if existing is not None and not rotate:
                raise FlagAlreadyIssuedError(
                    "flag_already_issued",
                    "A flag has already been issued for this team and challenge; "
                    "use rotate_flag before the round starts if re-deployment is required",
                )
            if existing is None and rotate:
                raise NotFoundError(
                    "flag_not_issued",
                    "Cannot rotate a flag that has not been issued yet",
                )
            flag = _generate_flag()
            salt_hex = secrets.token_hex(16)
            flag_hash = _hash_flag(salt_hex, flag)
            issued_at = self._now_text()
            if rotate:
                self._conn.execute(
                    "UPDATE flags SET salt = ?, flag_hash = ?, issued_at = ? "
                    "WHERE round_id = ? AND team_id = ? AND challenge_id = ?",
                    (salt_hex, flag_hash, issued_at, round_id, team_id, challenge_id),
                )
            else:
                self._conn.execute(
                    "INSERT INTO flags (round_id, team_id, challenge_id, salt, flag_hash, issued_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (round_id, team_id, challenge_id, salt_hex, flag_hash, issued_at),
                )
            return flag

    # ------------------------------------------------------------------ round transitions

    def start_round(self, round_id: str) -> Round:
        round_id = _require_id(round_id, "round_id")
        with self._write():
            round_row = self._get_round_row(round_id)
            if round_row["status"] != "created":
                raise InvalidStateError(
                    "invalid_transition",
                    f"Round '{round_id}' cannot start from status '{round_row['status']}'",
                )
            solvers = self._conn.execute(
                "SELECT id FROM teams WHERE round_id = ? AND role = 'solver' ORDER BY id",
                (round_id,),
            ).fetchall()
            challenges = self._conn.execute(
                "SELECT id FROM challenges WHERE round_id = ? ORDER BY id", (round_id,)
            ).fetchall()
            if not solvers:
                raise ConflictError("no_solver_teams", "Cannot start a round without solver teams")
            if not challenges:
                raise ConflictError("no_challenges", "Cannot start a round without challenges")
            missing: list[str] = []
            for solver in solvers:
                for challenge in challenges:
                    present = self._conn.execute(
                        "SELECT 1 FROM flags WHERE round_id = ? AND team_id = ? AND challenge_id = ?",
                        (round_id, solver["id"], challenge["id"]),
                    ).fetchone()
                    if present is None:
                        missing.append(f"{solver['id']}/{challenge['id']}")
            if missing:
                shown = ", ".join(missing[:10])
                if len(missing) > 10:
                    shown += f" (+{len(missing) - 10} more)"
                raise ConflictError(
                    "missing_flags",
                    f"Cannot start: flags have not been issued for {shown}",
                )
            started_at = self._now_text()
            self._conn.execute(
                "UPDATE rounds SET status = 'running', started_at = ? WHERE id = ?",
                (started_at, round_id),
            )
            return self._round_from_row(self._get_round_row(round_id))

    def close_round(self, round_id: str) -> Round:
        round_id = _require_id(round_id, "round_id")
        with self._write():
            round_row = self._get_round_row(round_id)
            if round_row["status"] != "running":
                raise InvalidStateError(
                    "invalid_transition",
                    f"Round '{round_id}' cannot close from status '{round_row['status']}'",
                )
            closed_at = self._now_text()
            self._conn.execute(
                "UPDATE rounds SET status = 'closed', closed_at = ? WHERE id = ?",
                (closed_at, round_id),
            )
            return self._round_from_row(self._get_round_row(round_id))

    def set_judge_narrative(self, round_id: str, narrative: str | None) -> Round:
        round_id = _require_id(round_id, "round_id")
        if narrative is not None:
            if not isinstance(narrative, str) or len(narrative) > MAX_JUDGE_NARRATIVE_CHARS:
                raise ValidationError(
                    "invalid_judge_narrative",
                    f"judge narrative must be a string of at most {MAX_JUDGE_NARRATIVE_CHARS} characters",
                )
        with self._write():
            self._get_round_row(round_id)
            self._conn.execute(
                "UPDATE rounds SET judge_narrative = ? WHERE id = ?", (narrative, round_id)
            )
            return self._round_from_row(self._get_round_row(round_id))

    # ------------------------------------------------------------------ usage

    def add_usage(
        self,
        round_id: str,
        team_id: str,
        *,
        tokens: int = 0,
        steps: int = 0,
        cost_usd: float = 0.0,
    ) -> Team:
        """Increment recorded usage. Budget enforcement happens in gateway/runtime."""
        round_id = _require_id(round_id, "round_id")
        team_id = _require_id(team_id, "team_id")
        tokens = _require_nonnegative_int(tokens, "tokens")
        steps = _require_nonnegative_int(steps, "steps")
        if (
            not isinstance(cost_usd, (int, float))
            or isinstance(cost_usd, bool)
            or not math.isfinite(float(cost_usd))
            or float(cost_usd) < 0
        ):
            raise ValidationError("invalid_cost", "cost_usd must be a finite non-negative number")
        cost_value = float(cost_usd)
        with self._write():
            self._get_team_row(round_id, team_id)
            self._conn.execute(
                "UPDATE teams SET tokens_used = tokens_used + ?, steps_used = steps_used + ?, "
                "cost_usd = cost_usd + ? WHERE round_id = ? AND id = ?",
                (tokens, steps, cost_value, round_id, team_id),
            )
            return self._team_from_row(self._get_team_row(round_id, team_id))

    # ------------------------------------------------------------------ auth / submissions

    def authenticate_team(self, token: str) -> Team:
        if not isinstance(token, str) or not token:
            raise AuthError("invalid_token", "Missing or invalid team token")
        computed = hash_token(token)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM teams WHERE token_hash = ?", (computed,)
            ).fetchone()
            if row is None:
                raise AuthError("invalid_token", "Missing or invalid team token")
            if not hmac.compare_digest(str(row["token_hash"]), computed):
                raise AuthError("invalid_token", "Missing or invalid team token")
            return self._team_from_row(row)

    def _insert_submission(
        self,
        round_id: str,
        team_id: str,
        challenge_id: str,
        submitted_at: str,
        accepted: bool,
        reason: str,
        points_awarded: int,
    ) -> int:
        cursor = self._conn.execute(
            "INSERT INTO submissions (round_id, team_id, challenge_id, submitted_at, accepted, reason, points_awarded) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (round_id, team_id, challenge_id, submitted_at, 1 if accepted else 0, reason, points_awarded),
        )
        return int(cursor.lastrowid)

    def submit_flag(
        self,
        token: str,
        round_id: str,
        challenge_id: str,
        flag: str,
        *,
        received_at: datetime | None = None,
    ) -> SubmissionResult:
        """Authenticate a team and verify a flag submission.

        Correct submissions are idempotent: the first one gets the challenge
        points and all later correct submissions return ``already_solved`` with
        zero additional points. Every authenticated submission attempt while the
        round is running or closed is recorded in the audit ledger. Rows never
        contain submitted flag plaintext.
        """
        if not isinstance(token, str) or not token:
            raise AuthError("invalid_token", "Missing or invalid team token")
        round_id = _require_id(round_id, "round_id")
        challenge_id = _require_id(challenge_id, "challenge_id")
        if not isinstance(flag, str) or not flag or len(flag) > MAX_SUBMITTED_FLAG_CHARS:
            raise ValidationError(
                "invalid_flag",
                f"flag must be a non-empty string of at most {MAX_SUBMITTED_FLAG_CHARS} characters",
            )
        received_dt = self.now() if received_at is None else normalize_timestamp(received_at)
        submitted_at = format_timestamp(received_dt)
        computed_token_hash = hash_token(token)
        with self._write():
            team_row = self._conn.execute(
                "SELECT * FROM teams WHERE token_hash = ?", (computed_token_hash,)
            ).fetchone()
            if team_row is None or not hmac.compare_digest(
                str(team_row["token_hash"]), computed_token_hash
            ):
                raise AuthError("invalid_token", "Missing or invalid team token")
            if team_row["round_id"] != round_id:
                raise ForbiddenError("team_not_in_round", "This team token does not belong to that round")
            if team_row["role"] != "solver":
                raise ForbiddenError("not_a_solver", "Only solver teams may submit flags")
            team_id = str(team_row["id"])
            round_row = self._get_round_row(round_id)
            challenge_row = self._get_challenge_row(round_id, challenge_id)

            if round_row["status"] != "running":
                self._insert_submission(
                    round_id, team_id, challenge_id, submitted_at, False, "round_not_running", 0
                )
                return SubmissionResult(
                    accepted=False,
                    reason="round_not_running",
                    submitted_at=submitted_at,
                    points=0,
                )

            flag_row = self._conn.execute(
                "SELECT salt, flag_hash FROM flags WHERE round_id = ? AND team_id = ? AND challenge_id = ?",
                (round_id, team_id, challenge_id),
            ).fetchone()
            matches = False
            if flag_row is not None:
                candidate = _hash_flag(str(flag_row["salt"]), flag)
                matches = hmac.compare_digest(str(flag_row["flag_hash"]), candidate)

            existing = self._conn.execute(
                "SELECT id, points_awarded FROM submissions "
                "WHERE round_id = ? AND team_id = ? AND challenge_id = ? AND reason = 'accepted' "
                "ORDER BY id LIMIT 1",
                (round_id, team_id, challenge_id),
            ).fetchone()

            if not matches:
                self._insert_submission(
                    round_id, team_id, challenge_id, submitted_at, False, "wrong_flag", 0
                )
                return SubmissionResult(
                    accepted=False,
                    reason="wrong_flag",
                    submitted_at=submitted_at,
                    points=0,
                )

            if existing is not None:
                self._insert_submission(
                    round_id, team_id, challenge_id, submitted_at, True, "already_solved", 0
                )
                return SubmissionResult(
                    accepted=True,
                    reason="already_solved",
                    submitted_at=submitted_at,
                    solve_id=int(existing["id"]),
                    points=0,
                )

            points = int(challenge_row["points"])
            solve_id = self._insert_submission(
                round_id, team_id, challenge_id, submitted_at, True, "accepted", points
            )
            return SubmissionResult(
                accepted=True,
                reason="accepted",
                submitted_at=submitted_at,
                solve_id=solve_id,
                points=points,
            )

    # ------------------------------------------------------------------ report convenience

    def build_report(
        self,
        round_id: str,
        judge_narrative: str | None = None,
        generated_at: str | None = None,
    ) -> tuple[dict[str, Any], str]:
        """Return ``(report_data, markdown)``; see ``report.build_report``."""
        from .report import build_report

        return build_report(
            self, round_id, judge_narrative=judge_narrative, generated_at=generated_at
        )
