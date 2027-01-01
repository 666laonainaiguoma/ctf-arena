from __future__ import annotations

import hmac
import json
import os
import signal
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib import error as urlerror
from urllib import request as urlrequest

from .util import clip_text, utc_now_iso


TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": (
                "Run a non-interactive shell command inside your assigned sandbox "
                "and return its exit code, stdout and stderr. The working directory "
                "is the configured sandbox workdir. Prefer non-interactive commands "
                "and avoid printing huge outputs."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "Shell command to execute inside the sandbox.",
                    }
                },
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_flag",
            "description": (
                "Submit a captured CTF flag to the control plane. Call this as soon "
                "as you have the real flag. The response reports whether it was "
                "accepted; a rejected flag does not end the run, so keep solving."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "flag": {
                        "type": "string",
                        "description": "The complete flag, for example FLAG{...}.",
                    }
                },
                "required": ["flag"],
                "additionalProperties": False,
            },
        },
    },
]


@dataclass
class ToolResult:
    content: str
    accepted: bool = False
    submission: dict[str, Any] | None = None


class MockSubmitter:
    """Offline submitter used by ``--mode mock`` and unit tests."""

    def __init__(self, expected_flag: str):
        self.expected_flag = expected_flag
        self.calls: list[str] = []

    def __call__(self, flag: str) -> dict[str, Any]:
        self.calls.append(flag)
        ok = hmac.compare_digest(
            str(flag).encode("utf-8"), str(self.expected_flag).encode("utf-8")
        )
        return {
            "accepted": ok,
            "reason": "accepted" if ok else "wrong_flag",
            "submitted_at": utc_now_iso(),
        }


class ControlPlaneSubmitter:
    """Submit flags to the control plane using a scoped team token.

    The token is only sent in the Authorization header and is never included in
    returned responses or exception messages.
    """

    def __init__(
        self,
        submit_url: str,
        team_token: str,
        round_id: str,
        challenge_id: str,
        timeout: float = 30.0,
    ):
        url = (submit_url or "").strip()
        if not (url.startswith("http://") or url.startswith("https://")):
            raise ValueError("submit URL must start with http:// or https://")
        self.submit_url = url
        self.team_token = team_token or ""
        self.round_id = round_id
        self.challenge_id = challenge_id
        self.timeout = float(timeout)
        self._opener = urlrequest.build_opener(urlrequest.ProxyHandler({}))

    def __call__(self, flag: str) -> dict[str, Any]:
        payload = json.dumps(
            {
                "round_id": self.round_id,
                "challenge_id": self.challenge_id,
                "flag": flag,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ctf-arena-agent-runtime/0.1",
        }
        if self.team_token:
            headers["Authorization"] = f"Bearer {self.team_token}"
        request = urlrequest.Request(
            self.submit_url, data=payload, headers=headers, method="POST"
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read(256 * 1024 + 1)
        except urlerror.HTTPError as exc:
            result: dict[str, Any] = {}
            try:
                body = exc.read(4096).decode("utf-8", errors="replace")
                parsed = json.loads(body)
                if isinstance(parsed, dict):
                    result = dict(parsed)
            except Exception:
                result = {}
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            result["accepted"] = result.get("accepted") is True
            result["http_status"] = exc.code
            result.setdefault("reason", f"http_{exc.code}")
            return result
        except (urlerror.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise RuntimeError(f"submission request failed: {reason}") from None

        if len(raw) > 256 * 1024:
            raise RuntimeError("submission response is too large")
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"submission response is not valid JSON: {exc}") from None
        if not isinstance(parsed, dict):
            raise RuntimeError("submission response is not a JSON object")
        return parsed


class ToolRunner:
    """Execute the runtime's bash and submit_flag tools.

    This is intentionally not a security sandbox: commands run as the runtime's
    OS user. Isolation must come from the VM and its network policy. Token-like
    variables are stripped from the shell environment as a defence-in-depth
    measure, and output is bounded.
    """

    def __init__(
        self,
        workdir: str | Path,
        command_timeout: float = 30.0,
        max_output_chars: int = 12000,
        submitter: Callable[[str], dict[str, Any]] | None = None,
    ):
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        if not self.workdir.is_dir():
            raise NotADirectoryError(f"workdir is not a directory: {self.workdir}")
        self.command_timeout = float(command_timeout)
        if self.command_timeout <= 0:
            raise ValueError("command_timeout must be positive")
        self.max_output_chars = int(max_output_chars)
        if self.max_output_chars <= 0:
            raise ValueError("max_output_chars must be positive")
        self.submitter = submitter

    def execute(
        self, name: Any, arguments: Any, timeout: float | None = None
    ) -> ToolResult:
        if not isinstance(name, str) or not name.strip():
            return ToolResult("Tool error: missing or invalid tool name.")
        if isinstance(arguments, str):
            raw_arguments = arguments
        elif arguments is None:
            raw_arguments = ""
        else:
            try:
                raw_arguments = json.dumps(arguments, ensure_ascii=False)
            except Exception:
                raw_arguments = str(arguments)
        try:
            parsed = json.loads(raw_arguments) if raw_arguments.strip() else {}
        except Exception as exc:
            return ToolResult(
                clip_text(
                    f"Tool error: arguments for {name} are not valid JSON: {exc}",
                    self.max_output_chars,
                )
            )
        if not isinstance(parsed, dict):
            return ToolResult(
                f"Tool error: arguments for {name} must be a JSON object."
            )

        if name == "bash":
            command = parsed.get("command")
            if not isinstance(command, str) or not command.strip():
                return ToolResult(
                    "Tool error: bash requires a non-empty string field 'command'."
                )
            try:
                content = self._run_bash(command, timeout=timeout)
            except Exception as exc:
                content = clip_text(
                    f"Tool error: command could not be executed: {type(exc).__name__}: {exc}",
                    self.max_output_chars,
                )
            return ToolResult(content)

        if name == "submit_flag":
            flag = parsed.get("flag")
            if not isinstance(flag, str) or not flag.strip():
                return ToolResult(
                    "Tool error: submit_flag requires a non-empty string field 'flag'."
                )
            return self._submit(flag)

        return ToolResult(
            f"Tool error: unknown tool {name!r}. Available tools: bash, submit_flag."
        )

    def _submit(self, flag: str) -> ToolResult:
        if self.submitter is None:
            response: dict[str, Any] = {
                "accepted": False,
                "reason": "submission_not_configured",
            }
        else:
            try:
                raw_response = self.submitter(flag)
                if isinstance(raw_response, dict):
                    try:
                        response = json.loads(
                            json.dumps(raw_response, ensure_ascii=False, default=str)
                        )
                    except Exception:
                        response = {
                            "accepted": False,
                            "reason": "invalid_submission_response",
                        }
                else:
                    response = {
                        "accepted": False,
                        "reason": "invalid_submission_response",
                    }
            except Exception as exc:
                response = {
                    "accepted": False,
                    "reason": "submission_error",
                    "error": clip_text(
                        f"{type(exc).__name__}: {exc}", self.max_output_chars
                    ),
                }
        accepted = response.get("accepted") is True
        content = clip_text(
            json.dumps(response, ensure_ascii=False, default=str),
            self.max_output_chars,
        )
        return ToolResult(content=content, accepted=accepted, submission=response)

    def _shell_env(self) -> dict[str, str]:
        env = os.environ.copy()
        for key in list(env):
            upper = key.upper()
            if (
                upper.startswith("ARENA_")
                or upper.startswith("CTF_ARENA_")
                or upper.endswith("_TOKEN")
                or upper.endswith("_API_KEY")
                or upper.endswith("_SECRET")
                or "PASSWORD" in upper
                or upper == "AUTHORIZATION"
            ):
                env.pop(key, None)
        return env

    @staticmethod
    def _kill_process_tree(proc: subprocess.Popen[Any]) -> None:
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
            except Exception:
                pass
            try:
                proc.kill()
            except Exception:
                pass
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _run_bash(self, command: str, timeout: float | None = None) -> str:
        effective_timeout = self.command_timeout if timeout is None else float(timeout)
        if effective_timeout <= 0:
            effective_timeout = 0.05

        popen_kwargs: dict[str, Any] = {
            "args": command,
            "shell": True,
            "cwd": str(self.workdir),
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": self._shell_env(),
            "bufsize": 1,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        else:
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(**popen_kwargs)

        out_bucket: dict[str, Any] = {"text": "", "total": 0}
        err_bucket: dict[str, Any] = {"text": "", "total": 0}

        def read_stream(
            stream: Any, bucket: dict[str, Any], cap: int
        ) -> None:
            kept: list[str] = []
            kept_chars = 0
            total = 0
            try:
                while True:
                    chunk = stream.read(2048)
                    if not chunk:
                        break
                    total += len(chunk)
                    if kept_chars < cap:
                        piece = chunk[: cap - kept_chars]
                        kept.append(piece)
                        kept_chars += len(piece)
            except Exception:
                pass
            finally:
                try:
                    stream.close()
                except Exception:
                    pass
            bucket["text"] = "".join(kept)
            bucket["total"] = total

        out_thread = threading.Thread(
            target=read_stream,
            args=(proc.stdout, out_bucket, self.max_output_chars),
            daemon=True,
        )
        err_thread = threading.Thread(
            target=read_stream,
            args=(proc.stderr, err_bucket, self.max_output_chars),
            daemon=True,
        )
        out_thread.start()
        err_thread.start()

        timed_out = False
        try:
            proc.wait(timeout=effective_timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            self._kill_process_tree(proc)
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass

        out_thread.join(timeout=2.0)
        err_thread.join(timeout=2.0)

        return_code = proc.poll()
        if return_code is None:
            try:
                proc.kill()
            except Exception:
                pass
            return_code = -1

        stdout = str(out_bucket.get("text", ""))
        stderr = str(err_bucket.get("text", ""))
        out_total = int(out_bucket.get("total", 0))
        err_total = int(err_bucket.get("total", 0))

        combined = (
            f"exit_code: {return_code}\n"
            f"timed_out: {'true' if timed_out else 'false'}\n"
            f"stdout:\n{stdout}\n"
            f"stderr:\n{stderr}"
        )
        notes: list[str] = []
        if out_total > len(stdout):
            notes.append(
                f"stdout truncated: kept {len(stdout)} of {out_total} chars"
            )
        if err_total > len(stderr):
            notes.append(
                f"stderr truncated: kept {len(stderr)} of {err_total} chars"
            )
        if notes:
            combined += "\n[" + "; ".join(notes) + "]"
        return clip_text(combined, self.max_output_chars)
