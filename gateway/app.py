"""FastAPI application: the single, authenticated LLM egress for CTF Arena."""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import __version__
from .audit import AuditLogger, payload_for_audit
from .auth import authenticate
from .budgets import BudgetLedger
from .config import (
    GatewayConfig,
    TeamConfig,
    UpstreamConfig,
    config_from_dict,
    load_config,
)

logger = logging.getLogger("ctf_arena_gateway")


class ModelNotAllowedError(Exception):
    """The requested model is not allowed for this team or has no upstream."""


def make_error(
    error_type: str,
    message: str,
    *,
    code: str | None = None,
    details: dict[str, Any] | None = None,
    upstream_status: int | None = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"type": error_type, "message": message}
    if code is not None:
        error["code"] = code
    if details is not None:
        error["details"] = details
    if upstream_status is not None:
        error["upstream_status"] = upstream_status
    return {"error": error}


def extract_usage(payload: Any) -> dict[str, int]:
    """Normalize OpenAI-style usage fields without trusting them blindly."""

    def _non_negative_int(value: Any) -> int:
        if isinstance(value, bool):
            return 0
        if isinstance(value, int):
            return max(0, value)
        if isinstance(value, float) and value.is_integer():
            return max(0, int(value))
        return 0

    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    prompt_tokens = _non_negative_int(usage.get("prompt_tokens"))
    completion_tokens = _non_negative_int(usage.get("completion_tokens"))
    total_tokens = _non_negative_int(usage.get("total_tokens"))
    if total_tokens == 0:
        total_tokens = prompt_tokens + completion_tokens
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
    }


def select_upstream(config: GatewayConfig, team: TeamConfig, model: str) -> UpstreamConfig:
    """Pick the default upstream first, then the first other upstream allowing the model."""

    if team.allowed_models is not None and model not in team.allowed_models:
        raise ModelNotAllowedError("The requested model is not allowed for this team.")

    names = [config.default_upstream] + [name for name in config.upstreams if name != config.default_upstream]
    if team.allowed_upstreams is not None:
        names = [name for name in names if name in team.allowed_upstreams]
    for name in names:
        upstream = config.upstreams[name]
        if upstream.models is None or model in upstream.models:
            return upstream
    raise ModelNotAllowedError("The requested model is not available to this team.")


def create_app(
    config: GatewayConfig | dict[str, Any] | Path | str,
    *,
    clock: Callable[[], float] | None = None,
) -> FastAPI:
    """Create the gateway app.

    ``clock`` is injectable for deterministic wall-clock budget tests. It only
    controls budget timestamps and does not affect audit timestamps or latency.
    """

    if isinstance(config, (str, Path)):
        gateway_config = load_config(config)
    elif isinstance(config, dict):
        gateway_config = config_from_dict(config)
    elif isinstance(config, GatewayConfig):
        gateway_config = config
    else:
        raise TypeError("config must be a GatewayConfig, mapping, or path")

    audit = AuditLogger(gateway_config.audit.path, max_payload_chars=gateway_config.audit.max_payload_chars)
    ledger = BudgetLedger(gateway_config.budgets_db)
    clock_fn = clock or time.time

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        http_client = getattr(app.state, "http_client", None)
        if http_client is not None:
            await http_client.aclose()

    app = FastAPI(
        title="CTF Arena LLM Gateway",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.config = gateway_config
    app.state.audit = audit
    app.state.ledger = ledger
    app.state.http_client = httpx.AsyncClient(trust_env=False, follow_redirects=False)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "ctf-arena-gateway", "version": __version__}

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> JSONResponse:
        started = time.perf_counter()
        request_id = uuid.uuid4().hex

        def finish(
            status_code: int,
            content: dict[str, Any],
            *,
            team_id: str | None = None,
            model: str | None = None,
            upstream: str | None = None,
            upstream_model: str | None = None,
            usage: dict[str, int] | None = None,
            error_type: str | None = None,
            raw_payload: Any = None,
            response_data: Any = None,
            upstream_status: int | None = None,
            extra_headers: dict[str, str] | None = None,
        ) -> JSONResponse:
            event: dict[str, Any] = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "request_id": request_id,
                "team_id": team_id,
                "model": model,
                "upstream": upstream,
                "status": status_code,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
                "usage": usage
                if usage is not None
                else {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            }
            if error_type is not None:
                event["error"] = error_type
            if upstream_model is not None and upstream_model != model:
                event["upstream_model"] = upstream_model
            if upstream_status is not None:
                event["upstream_status"] = upstream_status
            if gateway_config.audit.log_prompts:
                if raw_payload is not None:
                    event["request"] = payload_for_audit(raw_payload, gateway_config.audit.max_payload_chars)
                if response_data is not None:
                    event["response"] = payload_for_audit(
                        response_data, gateway_config.audit.max_payload_chars
                    )
            try:
                audit.write(event)
            except Exception:
                logger.exception("failed to write audit event %s", request_id)

            headers = {"X-Request-ID": request_id, "Cache-Control": "no-store"}
            if extra_headers:
                headers.update(extra_headers)
            return JSONResponse(status_code=status_code, content=content, headers=headers)

        team = authenticate(gateway_config, request.headers.get("authorization"))
        if team is None:
            return finish(
                401,
                make_error("unauthorized", "Missing or invalid bearer token."),
                error_type="unauthorized",
                extra_headers={"WWW-Authenticate": "Bearer"},
            )

        max_request_bytes = gateway_config.limits.max_request_bytes
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > max_request_bytes:
                    return finish(
                        413,
                        make_error("request_too_large", "Request body exceeds the configured limit."),
                        team_id=team.id,
                        error_type="request_too_large",
                    )
            except ValueError:
                pass

        body = await request.body()
        if len(body) > max_request_bytes:
            return finish(
                413,
                make_error("request_too_large", "Request body exceeds the configured limit."),
                team_id=team.id,
                error_type="request_too_large",
            )

        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return finish(
                400,
                make_error("invalid_json", "Request body must be valid JSON."),
                team_id=team.id,
                error_type="invalid_json",
            )

        if not isinstance(payload, dict):
            return finish(
                400,
                make_error("invalid_request", "Request body must be a JSON object."),
                team_id=team.id,
                error_type="invalid_request",
            )

        model = payload.get("model")
        if not isinstance(model, str) or not model.strip():
            return finish(
                400,
                make_error("invalid_request", "The 'model' field must be a non-empty string."),
                team_id=team.id,
                error_type="invalid_request",
                raw_payload=payload,
            )

        if payload.get("stream") not in (None, False):
            return finish(
                400,
                make_error("stream_not_supported", "Streaming responses are not supported by this gateway."),
                team_id=team.id,
                model=model,
                error_type="stream_not_supported",
                raw_payload=payload,
            )

        try:
            upstream = select_upstream(gateway_config, team, model)
        except ModelNotAllowedError as exc:
            return finish(
                403,
                make_error("model_not_allowed", str(exc)),
                team_id=team.id,
                model=model,
                error_type="model_not_allowed",
                raw_payload=payload,
            )

        upstream_model = upstream.resolve_model(model)
        forwarded_body = body
        if upstream_model != model:
            rewritten = dict(payload)
            rewritten["model"] = upstream_model
            forwarded_body = json.dumps(rewritten, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        upstream_headers = {"content-type": "application/json", "accept": "application/json"}
        if upstream.api_key_env is not None or upstream.api_key_file is not None:
            if upstream.api_key_env is not None:
                api_key = os.environ.get(upstream.api_key_env, "").strip()
            else:
                try:
                    api_key = upstream.api_key_file.read_text(encoding="utf-8").strip()
                except OSError:
                    api_key = ""
            if not api_key:
                return finish(
                    503,
                    make_error(
                        "upstream_not_configured",
                        "The selected model upstream is not configured on this gateway.",
                    ),
                    team_id=team.id,
                    model=model,
                    upstream=upstream.name,
                    upstream_model=upstream_model,
                    error_type="upstream_not_configured",
                    raw_payload=payload,
                )
            upstream_headers["authorization"] = f"Bearer {api_key}"

        try:
            allowed, budget_code, budget_details = ledger.check_and_reserve(
                team.id, team.budgets, clock_fn()
            )
        except Exception:
            logger.exception("budget check failed for team %s", team.id)
            return finish(
                500,
                make_error("internal_error", "Could not check the team budget."),
                team_id=team.id,
                model=model,
                upstream=upstream.name,
                upstream_model=upstream_model,
                error_type="internal_error",
                raw_payload=payload,
            )

        if not allowed:
            return finish(
                429,
                make_error(
                    "budget_exceeded",
                    "Team budget exceeded.",
                    code=budget_code,
                    details=budget_details,
                ),
                team_id=team.id,
                model=model,
                upstream=upstream.name,
                upstream_model=upstream_model,
                error_type="budget_exceeded",
                raw_payload=payload,
            )

        http_client: httpx.AsyncClient = app.state.http_client
        try:
            response = await http_client.post(
                upstream.chat_completions_url(),
                content=forwarded_body,
                headers=upstream_headers,
                timeout=upstream.timeout_seconds,
            )
        except httpx.TimeoutException:
            return finish(
                504,
                make_error("upstream_timeout", "The upstream model service timed out."),
                team_id=team.id,
                model=model,
                upstream=upstream.name,
                upstream_model=upstream_model,
                error_type="upstream_timeout",
                raw_payload=payload,
            )
        except httpx.HTTPError:
            return finish(
                502,
                make_error("upstream_error", "The upstream model service could not be reached."),
                team_id=team.id,
                model=model,
                upstream=upstream.name,
                upstream_model=upstream_model,
                error_type="upstream_error",
                raw_payload=payload,
            )

        if not (200 <= response.status_code < 300):
            return finish(
                502,
                make_error(
                    "upstream_error",
                    "The upstream model service returned an error.",
                    upstream_status=response.status_code,
                ),
                team_id=team.id,
                model=model,
                upstream=upstream.name,
                upstream_model=upstream_model,
                error_type="upstream_error",
                raw_payload=payload,
                upstream_status=response.status_code,
            )

        if len(response.content) > gateway_config.limits.max_response_bytes:
            return finish(
                502,
                make_error(
                    "upstream_response_too_large",
                    "The upstream model response exceeded the configured limit.",
                    upstream_status=response.status_code,
                ),
                team_id=team.id,
                model=model,
                upstream=upstream.name,
                upstream_model=upstream_model,
                error_type="upstream_response_too_large",
                raw_payload=payload,
                upstream_status=response.status_code,
            )

        try:
            data = response.json()
        except ValueError:
            return finish(
                502,
                make_error(
                    "upstream_invalid_response",
                    "The upstream model service returned invalid JSON.",
                    upstream_status=response.status_code,
                ),
                team_id=team.id,
                model=model,
                upstream=upstream.name,
                upstream_model=upstream_model,
                error_type="upstream_invalid_response",
                raw_payload=payload,
                upstream_status=response.status_code,
            )

        if not isinstance(data, dict):
            return finish(
                502,
                make_error(
                    "upstream_invalid_response",
                    "The upstream model service returned an unexpected response shape.",
                    upstream_status=response.status_code,
                ),
                team_id=team.id,
                model=model,
                upstream=upstream.name,
                upstream_model=upstream_model,
                error_type="upstream_invalid_response",
                raw_payload=payload,
                upstream_status=response.status_code,
            )

        usage = extract_usage(data)
        try:
            ledger.add_usage(team.id, usage)
        except Exception:
            logger.exception("failed to record token usage for team %s", team.id)
            return finish(
                500,
                make_error("internal_error", "Could not record token usage."),
                team_id=team.id,
                model=model,
                upstream=upstream.name,
                upstream_model=upstream_model,
                error_type="internal_error",
                raw_payload=payload,
                response_data=data,
                upstream_status=response.status_code,
            )

        return finish(
            200,
            data,
            team_id=team.id,
            model=model,
            upstream=upstream.name,
            upstream_model=upstream_model,
            usage=usage,
            raw_payload=payload,
            response_data=data,
            upstream_status=response.status_code,
        )

    return app
