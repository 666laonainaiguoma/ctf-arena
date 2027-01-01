from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable

from .audit import AuditLogger
from .config import AgentConfig
from .providers import ModelReply, ModelResponseError, ToolCall
from .tools import TOOLS, ToolRunner
from .util import clip_text, utc_now_iso

FLAG_PATTERN = re.compile(r"FLAG\{([0-9a-fA-F]{32})\}")


def _nonneg_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)) and value >= 0:
        return int(value)
    return 0


class Agent:
    """One bounded LLM tool-use loop running inside a role VM."""

    def __init__(
        self,
        config: AgentConfig,
        provider: Any,
        submitter: Callable[[str], dict[str, Any]] | None,
    ):
        self.config = config
        self.provider = provider
        self.submitter = submitter
        self._validate_config()

        # Normalise paths so callers may pass strings too.
        self.config.workdir = Path(self.config.workdir)
        self.config.log_path = Path(self.config.log_path)
        self.config.result_path = Path(self.config.result_path)

        self.tools = ToolRunner(
            workdir=self.config.workdir,
            command_timeout=self.config.command_timeout,
            max_output_chars=self.config.max_output_chars,
            submitter=submitter,
        )
        self.audit = AuditLogger(self.config.log_path)

    def _validate_config(self) -> None:
        if not isinstance(self.config.task_prompt, str) or not self.config.task_prompt.strip():
            raise ValueError("task_prompt must be a non-empty string")
        if not isinstance(self.config.system_prompt, str):
            raise ValueError("system_prompt must be a string")
        if (
            not isinstance(self.config.max_steps, int)
            or isinstance(self.config.max_steps, bool)
            or self.config.max_steps < 1
        ):
            raise ValueError("max_steps must be a positive integer")
        for name in ("max_wall_seconds", "command_timeout", "http_timeout"):
            value = getattr(self.config, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or value <= 0
            ):
                raise ValueError(f"{name} must be a positive number")
        if (
            not isinstance(self.config.max_output_chars, int)
            or isinstance(self.config.max_output_chars, bool)
            or self.config.max_output_chars < 1
        ):
            raise ValueError("max_output_chars must be a positive integer")
        if (
            not isinstance(self.config.max_total_tokens, int)
            or isinstance(self.config.max_total_tokens, bool)
            or self.config.max_total_tokens < 0
        ):
            raise ValueError("max_total_tokens must be a non-negative integer")

    def _write_result(self, result: dict[str, Any]) -> None:
        path = self.config.result_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(path.name + ".tmp")
        tmp_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(tmp_path, path)

    def run(self) -> dict[str, Any]:
        started_at = utc_now_iso()
        started = time.monotonic()
        deadline = started + float(self.config.max_wall_seconds)
        clip = self.config.max_output_chars
        usage: dict[str, int] = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.config.system_prompt},
            {"role": "user", "content": self.config.task_prompt},
        ]
        status: str | None = None
        error: str | None = None
        accepted = False
        final_answer: str | None = None
        last_submission: dict[str, Any] | None = None
        step = 0
        model_calls = 0

        try:
            self.audit.log(
                "run_start",
                mode=self.config.mode,
                round_id=self.config.round_id,
                challenge_id=self.config.challenge_id,
                model=self.config.model,
                workdir=str(self.config.workdir),
                max_steps=self.config.max_steps,
                max_wall_seconds=self.config.max_wall_seconds,
                command_timeout=self.config.command_timeout,
                http_timeout=self.config.http_timeout,
                max_output_chars=clip,
                max_total_tokens=self.config.max_total_tokens,
                tools=[tool["function"]["name"] for tool in TOOLS],
                system_prompt=clip_text(self.config.system_prompt, clip),
                task_prompt=clip_text(self.config.task_prompt, clip),
            )

            for step in range(1, self.config.max_steps + 1):
                if time.monotonic() >= deadline:
                    status = "wall_timeout"
                    error = "wall-clock budget exhausted before the next model call"
                    break
                if (
                    self.config.max_total_tokens > 0
                    and usage["total_tokens"] >= self.config.max_total_tokens
                ):
                    status = "token_budget_exhausted"
                    error = (
                        f"token budget reached ({usage['total_tokens']} >= "
                        f"{self.config.max_total_tokens})"
                    )
                    break

                remaining = deadline - time.monotonic()
                request_timeout = min(
                    float(self.config.http_timeout), max(0.05, remaining)
                )
                model_calls += 1
                self.audit.log(
                    "model_request",
                    step=step,
                    message_count=len(messages),
                    timeout_seconds=round(request_timeout, 3),
                )
                request_started = time.monotonic()
                try:
                    reply = self.provider.chat(
                        messages=messages,
                        tools=TOOLS,
                        model=self.config.model,
                        timeout=request_timeout,
                    )
                    if not isinstance(reply, ModelReply):
                        raise ModelResponseError(
                            f"provider returned unsupported reply type: {type(reply).__name__}"
                        )
                except Exception as exc:
                    elapsed_ms = int((time.monotonic() - request_started) * 1000)
                    error = clip_text(f"{type(exc).__name__}: {exc}", 1000)
                    if time.monotonic() >= deadline:
                        status = "wall_timeout"
                        error = "wall-clock budget exhausted while waiting for the model"
                    else:
                        status = "model_error"
                    self.audit.log(
                        "model_error", step=step, error=error, elapsed_ms=elapsed_ms
                    )
                    break

                reply_usage = reply.usage if isinstance(reply.usage, dict) else {}
                prompt_tokens = _nonneg_int(reply_usage.get("prompt_tokens"))
                completion_tokens = _nonneg_int(reply_usage.get("completion_tokens"))
                total_tokens = _nonneg_int(reply_usage.get("total_tokens"))
                if total_tokens == 0 and (prompt_tokens or completion_tokens):
                    total_tokens = prompt_tokens + completion_tokens
                usage["prompt_tokens"] += prompt_tokens
                usage["completion_tokens"] += completion_tokens
                usage["total_tokens"] += total_tokens

                tool_calls: list[ToolCall] = []
                if isinstance(reply.tool_calls, list):
                    for call in reply.tool_calls:
                        if isinstance(call, ToolCall):
                            if not call.id:
                                call.id = f"call_{step}_{len(tool_calls) + 1}"
                            tool_calls.append(call)

                self.audit.log(
                    "model_reply",
                    step=step,
                    content=clip_text(reply.content, clip)
                    if reply.content is not None
                    else None,
                    tool_calls=[
                        {
                            "id": call.id,
                            "name": call.name,
                            "arguments": clip_text(call.arguments, clip),
                        }
                        for call in tool_calls
                    ],
                    usage=reply_usage,
                    finish_reason=reply.finish_reason,
                    elapsed_ms=int((time.monotonic() - request_started) * 1000),
                )

                if time.monotonic() >= deadline:
                    status = "wall_timeout"
                    error = "wall-clock budget exhausted during the model request"
                    break

                if tool_calls:
                    assistant_message: dict[str, Any] = {
                        "role": "assistant",
                        "content": reply.content or "",
                        "tool_calls": [
                            {
                                "id": call.id,
                                "type": "function",
                                "function": {
                                    "name": call.name,
                                    "arguments": call.arguments,
                                },
                            }
                            for call in tool_calls
                        ],
                    }
                    messages.append(assistant_message)
                    for call in tool_calls:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            status = "wall_timeout"
                            error = "wall-clock budget exhausted before a tool call"
                            break
                        self.audit.log(
                            "tool_call",
                            step=step,
                            tool_call_id=call.id,
                            name=call.name,
                            arguments=clip_text(call.arguments, clip),
                        )
                        tool_started = time.monotonic()
                        result = self.tools.execute(
                            call.name,
                            call.arguments,
                            timeout=min(
                                float(self.config.command_timeout),
                                max(0.05, remaining),
                            ),
                        )
                        elapsed_ms = int((time.monotonic() - tool_started) * 1000)
                        tool_message: dict[str, Any] = {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": result.content,
                        }
                        if call.name:
                            tool_message["name"] = call.name
                        messages.append(tool_message)
                        self.audit.log(
                            "tool_result",
                            step=step,
                            tool_call_id=call.id,
                            name=call.name,
                            content=clip_text(result.content, clip),
                            accepted=bool(result.accepted),
                            elapsed_ms=elapsed_ms,
                        )
                        if result.accepted:
                            accepted = True
                            last_submission = result.submission
                            status = "accepted_flag"
                            break
                    if status is not None:
                        break
                    if time.monotonic() >= deadline:
                        status = "wall_timeout"
                        error = "wall-clock budget exhausted during tool execution"
                        break
                    continue

                final_answer = reply.content or ""
                self.audit.log(
                    "final_answer", step=step, content=clip_text(final_answer, clip)
                )
                if not accepted:
                    match = FLAG_PATTERN.search(final_answer)
                    if match:
                        candidate = "FLAG{" + match.group(1).lower() + "}"
                        self.audit.log("auto_submit", step=step, flag=candidate)
                        auto_result = self.tools.execute(
                            "submit_flag", json.dumps({"flag": candidate})
                        )
                        last_submission = auto_result.submission
                        self.audit.log(
                            "auto_submit_result",
                            step=step,
                            accepted=bool(auto_result.accepted),
                            response=clip_text(auto_result.content, clip),
                        )
                        if auto_result.accepted:
                            accepted = True
                            status = "accepted_flag"
                if status is not None:
                    break
                status = "final_answer"
                break

            if status is None:
                status = "max_steps"
                error = (
                    f"reached max_steps={self.config.max_steps} without an accepted flag"
                )
        except Exception as exc:
            status = "runtime_error"
            error = clip_text(f"{type(exc).__name__}: {exc}", 1000)
            try:
                self.audit.log("runtime_error", step=step, error=error)
            except Exception:
                pass

        finished_at = utc_now_iso()
        elapsed_seconds = round(time.monotonic() - started, 3)
        result: dict[str, Any] = {
            "status": status,
            "accepted": bool(accepted),
            "final_answer": clip_text(final_answer, clip)
            if final_answer is not None
            else None,
            "steps": model_calls,
            "usage": usage,
            "elapsed_seconds": elapsed_seconds,
            "model": self.config.model,
            "round_id": self.config.round_id,
            "challenge_id": self.config.challenge_id,
            "mode": self.config.mode,
            "submission": last_submission,
            "error": error,
            "started_at": started_at,
            "finished_at": finished_at,
            "log_path": str(self.config.log_path),
            "result_path": str(self.config.result_path),
        }
        try:
            self.audit.log(
                "run_end",
                status=status,
                accepted=bool(accepted),
                steps=model_calls,
                usage=usage,
                elapsed_seconds=elapsed_seconds,
                error=error,
                final_answer=result["final_answer"],
                submission=last_submission,
            )
            self._write_result(result)
        finally:
            self.audit.close()
        return result
