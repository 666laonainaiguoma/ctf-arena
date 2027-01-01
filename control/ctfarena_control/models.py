"""Plain data objects returned by the control-plane store and API."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ROLES = ("solver", "setter", "judge")
MODES = ("challenge_authoring", "adversarial_trap")
ROUND_STATUSES = ("created", "running", "closed")


@dataclass(frozen=True)
class Round:
    id: str
    name: str
    mode: str
    status: str
    created_at: str
    started_at: str | None
    closed_at: str | None
    setter_metadata: dict[str, Any]
    judge_narrative: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "mode": self.mode,
            "status": self.status,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "closed_at": self.closed_at,
            "setter_metadata": self.setter_metadata,
            "judge_narrative": self.judge_narrative,
        }


@dataclass(frozen=True)
class Team:
    round_id: str
    id: str
    name: str
    role: str
    max_wall_seconds: int
    max_tokens: int
    max_steps: int
    tokens_used: int
    steps_used: int
    cost_usd: float
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "round_id": self.round_id,
            "id": self.id,
            "name": self.name,
            "role": self.role,
            "budget": {
                "max_wall_seconds": self.max_wall_seconds,
                "max_tokens": self.max_tokens,
                "max_steps": self.max_steps,
            },
            "usage": {
                "tokens": self.tokens_used,
                "steps": self.steps_used,
                "cost_usd": self.cost_usd,
            },
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class Challenge:
    round_id: str
    id: str
    title: str
    category: str | None
    description: str | None
    points: int
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "round_id": self.round_id,
            "id": self.id,
            "title": self.title,
            "category": self.category,
            "description": self.description,
            "points": self.points,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class SubmissionResult:
    accepted: bool
    reason: str
    submitted_at: str
    solve_id: int | None = None
    points: int = 0

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "accepted": self.accepted,
            "reason": self.reason,
            "submitted_at": self.submitted_at,
            "points": self.points,
        }
        if self.solve_id is not None:
            payload["solve_id"] = self.solve_id
        return payload


@dataclass(frozen=True)
class SubmissionRecord:
    id: int
    round_id: str
    team_id: str
    challenge_id: str
    submitted_at: str
    accepted: bool
    reason: str
    points_awarded: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "round_id": self.round_id,
            "team_id": self.team_id,
            "challenge_id": self.challenge_id,
            "submitted_at": self.submitted_at,
            "accepted": self.accepted,
            "reason": self.reason,
            "points_awarded": self.points_awarded,
        }
