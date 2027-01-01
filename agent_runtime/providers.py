from __future__ import annotations

import json
import socket
from dataclasses import dataclass, field
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest


class ModelError(Exception):
    """Base class for model-call failures."""


class ModelTransportError(ModelError):
    """The gateway could not be reached or returned a non-success HTTP status."""

    def __init__(self, message: str, *, status: int | None = None, timed_out: bool = False):
        super().__init__(message)
        self.status = status
        self.timed_out = timed_out


class ModelResponseError(ModelError):
    """The gateway returned malformed JSON or an unusable chat-completion shape."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass
class ModelReply:
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    finish_reason: str | None = None


def completions_url(base_url: str) -> str:
    """Return the chat-completions URL for an OpenAI-compatible base URL."""

    base = (base_url or "").strip()
    if not base:
        raise ValueError("gateway URL must not be empty")
    if not (base.startswith("http://") or base.startswith("https://")):
        raise ValueError("gateway URL must start with http:// or https://")
    base = base.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _parse_usage(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    parsed: dict[str, int] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = raw.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) and value >= 0:
            parsed[key] = int(value)
    return parsed


def parse_chat_response(payload: Any) -> ModelReply:
    """Validate and normalise an OpenAI-compatible chat-completion response.

    Individual malformed tool calls are preserved as empty-name calls instead
    of raising, so the agent can return a tool error to the model. Structural
    failures (no choices, missing message) raise :class:`ModelResponseError`.
    """

    if not isinstance(payload, dict):
        raise ModelResponseError("model response is not a JSON object")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ModelResponseError("model response has no choices")
    choice = choices[0]
    if not isinstance(choice, dict):
        raise ModelResponseError("model response choice is not an object")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise ModelResponseError("model response choice has no message object")

    content = message.get("content")
    if content is not None and not isinstance(content, str):
        try:
            content = json.dumps(content, ensure_ascii=False)
        except Exception:
            content = str(content)

    tool_calls: list[ToolCall] = []
    raw_tool_calls = message.get("tool_calls")
    if isinstance(raw_tool_calls, list):
        for item in raw_tool_calls:
            if not isinstance(item, dict):
                tool_calls.append(ToolCall(id="", name="", arguments=""))
                continue
            raw_id = item.get("id")
            call_id = str(raw_id) if isinstance(raw_id, (str, int)) else ""
            function = item.get("function")
            name = ""
            arguments = ""
            if isinstance(function, dict):
                raw_name = function.get("name")
                if isinstance(raw_name, str):
                    name = raw_name
                raw_arguments = function.get("arguments")
                if isinstance(raw_arguments, str):
                    arguments = raw_arguments
                elif raw_arguments is not None:
                    try:
                        arguments = json.dumps(raw_arguments, ensure_ascii=False)
                    except Exception:
                        arguments = str(raw_arguments)
            tool_calls.append(ToolCall(id=call_id, name=name, arguments=arguments))

    finish_reason = choice.get("finish_reason")
    if not isinstance(finish_reason, str):
        finish_reason = None
    return ModelReply(
        content=content,
        tool_calls=tool_calls,
        usage=_parse_usage(payload.get("usage")),
        finish_reason=finish_reason,
    )


class GatewayClient:
    """Minimal OpenAI-compatible chat-completions client using urllib."""

    def __init__(
        self,
        base_url: str,
        token: str = "",
        default_timeout: float = 120.0,
        max_response_bytes: int = 8 * 1024 * 1024,
    ):
        self.url = completions_url(base_url)
        self.token = token or ""
        self.default_timeout = float(default_timeout)
        self.max_response_bytes = int(max_response_bytes)
        # The gateway is local to the lab; do not let ambient proxy settings
        # intercept control-plane traffic.
        self._opener = urlrequest.build_opener(urlrequest.ProxyHandler({}))

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        timeout: float | None = None,
    ) -> ModelReply:
        body = {
            "model": model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "stream": False,
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ctf-arena-agent-runtime/0.1",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urlrequest.Request(
            self.url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        effective_timeout = self.default_timeout if timeout is None else float(timeout)
        try:
            with self._opener.open(request, timeout=effective_timeout) as response:
                data = response.read(self.max_response_bytes + 1)
        except urlerror.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(4096).decode("utf-8", errors="replace")
            except Exception:
                pass
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            message = f"gateway returned HTTP {exc.code}"
            if detail:
                message += f": {detail[:500]}"
            raise ModelTransportError(message, status=exc.code) from None
        except (TimeoutError, socket.timeout):
            raise ModelTransportError("model request timed out", timed_out=True) from None
        except urlerror.URLError as exc:
            reason = exc.reason
            timed_out = isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(reason).lower()
            raise ModelTransportError(
                f"could not reach model gateway: {reason}", timed_out=timed_out
            ) from None
        except OSError as exc:
            raise ModelTransportError(f"model request failed: {exc}") from None

        if len(data) > self.max_response_bytes:
            raise ModelResponseError("model response is too large")
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModelResponseError(f"invalid JSON from gateway: {exc}") from None
        return parse_chat_response(payload)


class MockProvider:
    """Deterministic offline provider used by ``--mode mock`` and smoke tests."""

    def __init__(self, mock_flag: str):
        self.mock_flag = mock_flag
        self.calls = 0

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        timeout: float | None = None,
    ) -> ModelReply:
        self.calls += 1
        if self.calls == 1:
            return ModelReply(
                content=None,
                tool_calls=[
                    ToolCall(
                        id="mock-bash-1",
                        name="bash",
                        arguments=json.dumps({"command": "echo mock-ok"}),
                    )
                ],
                usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                finish_reason="tool_calls",
            )
        if self.calls == 2:
            return ModelReply(
                content=None,
                tool_calls=[
                    ToolCall(
                        id="mock-submit-1",
                        name="submit_flag",
                        arguments=json.dumps({"flag": self.mock_flag}),
                    )
                ],
                usage={"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
                finish_reason="tool_calls",
            )
        return ModelReply(
            content=f"Mock run complete; submitted flag was {self.mock_flag}.",
            usage={"prompt_tokens": 8, "completion_tokens": 8, "total_tokens": 16},
            finish_reason="stop",
        )
