"""FastAPI application for the CTF Arena control plane.

Public (authenticated by per-team token):
    GET  /healthz
    POST /api/v1/submissions

Admin (authenticated by the admin bearer token supplied at app creation):
    POST /api/v1/admin/rounds
    POST /api/v1/admin/rounds/{round_id}/teams
    POST /api/v1/admin/rounds/{round_id}/challenges
    POST /api/v1/admin/rounds/{round_id}/flags
    POST /api/v1/admin/rounds/{round_id}/start
    POST /api/v1/admin/rounds/{round_id}/close
    POST /api/v1/admin/rounds/{round_id}/teams/{team_id}/usage
    PUT  /api/v1/admin/rounds/{round_id}/judge-narrative

The server deliberately has no request-body logging middleware. Do not put it
behind a proxy that logs request bodies: the admin flag endpoint returns
plaintext flags once by design.
"""

from __future__ import annotations

import hmac
import json
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import SCHEMA_VERSION, __version__
from .errors import (
    ArenaError,
    AuthError,
    BadRequestError,
    ForbiddenError,
    PayloadTooLargeError,
    ValidationError,
)
from .store import Store


class CreateRoundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    mode: Literal["challenge_authoring", "adversarial_trap"] = "challenge_authoring"
    setter_metadata: dict[str, Any] = Field(default_factory=dict)


class AddTeamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str | None = None
    role: Literal["solver", "setter", "judge"] = "solver"
    max_wall_seconds: int = Field(default=3600, gt=0)
    max_tokens: int = Field(default=200_000, gt=0)
    max_steps: int = Field(default=100, gt=0)


class AddChallengeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    points: int = Field(default=100, gt=0)
    category: str | None = None
    description: str | None = None


class IssueFlagRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: str
    challenge_id: str


class UsageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tokens: int = Field(default=0, ge=0)
    steps: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0)


class JudgeNarrativeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    narrative: str = Field(max_length=100_000)


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if not header:
        return None
    parts = header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def create_app(
    store: Store | str | Path,
    admin_token: str | None = None,
    *,
    max_submission_bytes: int = 16_384,
) -> FastAPI:
    """Create the FastAPI app.

    ``admin_token`` is supplied by the operator (normally via
    ``CTFARENA_ADMIN_TOKEN``). If it is missing or empty, admin endpoints are
    disabled and return 403.
    """
    if not isinstance(store, Store):
        store = Store(store)
    if not isinstance(max_submission_bytes, int) or max_submission_bytes <= 0:
        raise ValueError("max_submission_bytes must be a positive integer")
    active_store = store
    active_admin_token = admin_token or None

    app = FastAPI(
        title="CTF Arena Control Plane",
        version=__version__,
        description="Round state, per-team flags, submission verification and audit ledger.",
    )
    app.state.store = active_store
    app.state.admin_token = active_admin_token

    @app.exception_handler(ArenaError)
    async def arena_error_handler(request: Request, exc: ArenaError) -> JSONResponse:
        payload: dict[str, Any] = {"error": exc.code, "message": str(exc)}
        if request.url.path == "/api/v1/submissions":
            payload["accepted"] = False
            payload["reason"] = exc.code
        return JSONResponse(status_code=exc.status_code, content=payload)

    def check_admin(request: Request) -> None:
        if active_admin_token is None:
            raise ForbiddenError(
                "admin_disabled",
                "Admin API is disabled; create the app with an admin token",
            )
        token = _bearer_token(request)
        if token is None:
            raise AuthError("invalid_admin_token", "Missing or invalid admin bearer token")
        if not hmac.compare_digest(
            token.encode("utf-8"), active_admin_token.encode("utf-8")
        ):
            raise AuthError("invalid_admin_token", "Missing or invalid admin bearer token")

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "ctfarena-control",
            "version": __version__,
            "schema_version": SCHEMA_VERSION,
        }

    @app.post("/api/v1/submissions")
    async def submit_flag(request: Request) -> JSONResponse:
        # Capture server receive time immediately, before parsing or verifying.
        received_at = active_store.now()
        token = _bearer_token(request)
        if token is None:
            raise AuthError("invalid_token", "Missing or invalid team token")
        # Authenticate before reading the body so an invalid token is always 401.
        active_store.authenticate_team(token)
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared_length = int(content_length)
            except ValueError:
                declared_length = -1
            if declared_length > max_submission_bytes:
                raise PayloadTooLargeError("payload_too_large", "Submission body is too large")
        raw = await request.body()
        if len(raw) > max_submission_bytes:
            raise PayloadTooLargeError("payload_too_large", "Submission body is too large")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise BadRequestError("invalid_json", "Request body must be valid UTF-8 JSON") from exc
        if not isinstance(payload, dict):
            raise ValidationError("invalid_submission_fields", "Request body must be a JSON object")
        round_id = payload.get("round_id")
        challenge_id = payload.get("challenge_id")
        flag = payload.get("flag")
        if (
            not isinstance(round_id, str)
            or not round_id
            or not isinstance(challenge_id, str)
            or not challenge_id
            or not isinstance(flag, str)
            or not flag
        ):
            raise ValidationError(
                "invalid_submission_fields",
                "round_id, challenge_id and flag must be non-empty strings",
            )
        result = active_store.submit_flag(
            token,
            round_id,
            challenge_id,
            flag,
            received_at=received_at,
        )
        return JSONResponse(result.to_dict(), headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/admin/rounds", status_code=201)
    def admin_create_round(body: CreateRoundRequest, request: Request) -> dict[str, Any]:
        check_admin(request)
        round_obj = active_store.create_round(
            body.id,
            body.name,
            mode=body.mode,
            setter_metadata=body.setter_metadata,
        )
        return round_obj.to_dict()

    @app.post("/api/v1/admin/rounds/{round_id}/teams", status_code=201)
    def admin_add_team(
        round_id: str, body: AddTeamRequest, request: Request
    ) -> JSONResponse:
        check_admin(request)
        team, token = active_store.add_team(
            round_id,
            body.id,
            name=body.name,
            role=body.role,
            max_wall_seconds=body.max_wall_seconds,
            max_tokens=body.max_tokens,
            max_steps=body.max_steps,
        )
        return JSONResponse(
            status_code=201,
            content={"team": team.to_dict(), "token": token},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/v1/admin/rounds/{round_id}/challenges", status_code=201)
    def admin_add_challenge(
        round_id: str, body: AddChallengeRequest, request: Request
    ) -> dict[str, Any]:
        check_admin(request)
        challenge = active_store.add_challenge(
            round_id,
            body.id,
            title=body.title,
            points=body.points,
            category=body.category,
            description=body.description,
        )
        return challenge.to_dict()

    @app.post("/api/v1/admin/rounds/{round_id}/flags", status_code=201)
    def admin_issue_flag(
        round_id: str, body: IssueFlagRequest, request: Request
    ) -> JSONResponse:
        check_admin(request)
        flag = active_store.issue_flag(round_id, body.team_id, body.challenge_id)
        return JSONResponse(
            status_code=201,
            content={
                "team_id": body.team_id,
                "challenge_id": body.challenge_id,
                "flag": flag,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/v1/admin/rounds/{round_id}/start")
    def admin_start_round(round_id: str, request: Request) -> dict[str, Any]:
        check_admin(request)
        return active_store.start_round(round_id).to_dict()

    @app.post("/api/v1/admin/rounds/{round_id}/close")
    def admin_close_round(round_id: str, request: Request) -> dict[str, Any]:
        check_admin(request)
        return active_store.close_round(round_id).to_dict()

    @app.post("/api/v1/admin/rounds/{round_id}/teams/{team_id}/usage")
    def admin_add_usage(
        round_id: str, team_id: str, body: UsageRequest, request: Request
    ) -> dict[str, Any]:
        check_admin(request)
        team = active_store.add_usage(
            round_id,
            team_id,
            tokens=body.tokens,
            steps=body.steps,
            cost_usd=body.cost_usd,
        )
        return team.to_dict()

    @app.put("/api/v1/admin/rounds/{round_id}/judge-narrative")
    def admin_set_judge_narrative(
        round_id: str, body: JudgeNarrativeRequest, request: Request
    ) -> dict[str, Any]:
        check_admin(request)
        return active_store.set_judge_narrative(round_id, body.narrative).to_dict()

    return app


def app_from_env() -> FastAPI:
    """Uvicorn factory reading CTFARENA_DB and CTFARENA_ADMIN_TOKEN."""
    db_path = os.environ.get("CTFARENA_DB", "artifacts/control/arena.sqlite3")
    admin_token = os.environ.get("CTFARENA_ADMIN_TOKEN") or None
    return create_app(Store(db_path), admin_token=admin_token)
