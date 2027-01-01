from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .agent import Agent
from .config import AgentConfig, DEFAULT_SYSTEM_PROMPT
from .providers import GatewayClient, MockProvider
from .tools import ControlPlaneSubmitter, MockSubmitter

DEFAULT_GATEWAY_URL = "http://127.0.0.1:8081/v1"
DEFAULT_MODEL = "qwen3:8b"
DEFAULT_MOCK_FLAG = "FLAG{" + ("0123456789abcdef" * 2) + "}"
DEFAULT_MOCK_TASK = (
    "Mock challenge: use the bash tool to run a harmless command, then submit "
    "the sample flag with submit_flag. This is an offline smoke test."
)


class ConfigError(Exception):
    pass


def _env_or_default(cli_value: str | None, env_name: str, default: str | None) -> str | None:
    if cli_value is not None:
        return cli_value
    if env_name in os.environ:
        return os.environ[env_name]
    return default


def _resolve_int(
    cli_value: int | None, env_name: str, default: int, minimum: int
) -> int:
    if cli_value is not None:
        value = cli_value
    elif os.environ.get(env_name, "").strip():
        try:
            value = int(os.environ[env_name])
        except ValueError:
            raise ConfigError(f"{env_name} must be an integer") from None
    else:
        value = default
    if value < minimum:
        raise ConfigError(f"{env_name} / CLI value must be >= {minimum}")
    return value


def _resolve_float(
    cli_value: float | None, env_name: str, default: float
) -> float:
    if cli_value is not None:
        value = cli_value
    elif os.environ.get(env_name, "").strip():
        try:
            value = float(os.environ[env_name])
        except ValueError:
            raise ConfigError(f"{env_name} must be a number") from None
    else:
        value = default
    if value <= 0:
        raise ConfigError(f"{env_name} / CLI value must be > 0")
    return value


def _read_file(path_value: str, label: str) -> str:
    try:
        return Path(path_value).read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Could not read {label} file {path_value!r}: {exc}") from None


def _pick_prompt(
    inline: str | None,
    file_value: str | None,
    env_file: str,
    env_inline: str,
    label: str,
    default: str | None,
) -> str | None:
    if inline is not None:
        return inline
    if file_value:
        return _read_file(file_value, label)
    env_path = os.environ.get(env_file, "").strip()
    if env_path:
        return _read_file(env_path, label)
    if env_inline in os.environ:
        return os.environ[env_inline]
    return default


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent_runtime",
        description=(
            "Run one bounded LLM tool-use loop inside a CTF Arena role VM. "
            "Live mode calls an OpenAI-compatible gateway and the control plane; "
            "mock mode is fully offline."
        ),
    )
    parser.add_argument("--version", action="version", version=f"ctf-arena-agent-runtime {__version__}")
    parser.add_argument("--mode", choices=("live", "mock"), default=None)
    parser.add_argument("--gateway-url", default=None, help="OpenAI-compatible base URL, usually ending in /v1")
    parser.add_argument("--gateway-token", default=None, help="Bearer token for the model gateway")
    parser.add_argument("--model", default=None)
    parser.add_argument("--submit-url", default=None, help="Full control-plane submissions URL")
    parser.add_argument("--team-token", default=None, help="Bearer token for the control plane")
    parser.add_argument("--round-id", default=None)
    parser.add_argument("--challenge-id", default=None)
    parser.add_argument("--workdir", default=None, help="Working directory for bash commands")

    parser.add_argument("--system-prompt", default=None)
    parser.add_argument("--system-prompt-file", default=None)
    parser.add_argument("--task-prompt", default=None)
    parser.add_argument("--task-prompt-file", default=None)

    parser.add_argument("--max-steps", type=int, default=None)
    parser.add_argument("--max-wall-seconds", type=float, default=None)
    parser.add_argument("--command-timeout", type=float, default=None)
    parser.add_argument("--http-timeout", type=float, default=None)
    parser.add_argument("--max-output-chars", type=int, default=None)
    parser.add_argument("--max-total-tokens", type=int, default=None)
    parser.add_argument("--log-path", default=None)
    parser.add_argument("--result-path", default=None)
    parser.add_argument("--mock-flag", default=None, help="Expected flag for offline mock mode")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        mode = _env_or_default(args.mode, "ARENA_MODE", "live") or "live"
        if mode not in ("live", "mock"):
            raise ConfigError("ARENA_MODE / --mode must be 'live' or 'mock'")

        round_default = "mock-round" if mode == "mock" else None
        challenge_default = "mock-challenge" if mode == "mock" else None
        round_id = _env_or_default(args.round_id, "ARENA_ROUND_ID", round_default)
        challenge_id = _env_or_default(
            args.challenge_id, "ARENA_CHALLENGE_ID", challenge_default
        )
        gateway_url = _env_or_default(
            args.gateway_url, "ARENA_GATEWAY_URL", DEFAULT_GATEWAY_URL
        )
        gateway_token = _env_or_default(args.gateway_token, "ARENA_GATEWAY_TOKEN", "")
        model = _env_or_default(args.model, "ARENA_MODEL", DEFAULT_MODEL) or DEFAULT_MODEL
        submit_url = _env_or_default(args.submit_url, "ARENA_SUBMIT_URL", None)
        team_token = _env_or_default(args.team_token, "ARENA_TEAM_TOKEN", "")
        workdir = _env_or_default(args.workdir, "ARENA_WORKDIR", os.getcwd()) or os.getcwd()
        log_path = _env_or_default(
            args.log_path,
            "ARENA_LOG_PATH",
            str(Path("artifacts") / "agent_runtime" / "agent_run.jsonl"),
        )
        result_path = _env_or_default(
            args.result_path,
            "ARENA_RESULT_PATH",
            str(Path("artifacts") / "agent_runtime" / "agent_result.json"),
        )
        mock_flag = _env_or_default(args.mock_flag, "ARENA_MOCK_FLAG", DEFAULT_MOCK_FLAG) or DEFAULT_MOCK_FLAG

        max_steps = _resolve_int(args.max_steps, "ARENA_MAX_STEPS", 20, 1)
        max_wall_seconds = _resolve_float(args.max_wall_seconds, "ARENA_MAX_WALL_SECONDS", 900.0)
        command_timeout = _resolve_float(args.command_timeout, "ARENA_COMMAND_TIMEOUT", 30.0)
        http_timeout = _resolve_float(args.http_timeout, "ARENA_HTTP_TIMEOUT", 120.0)
        max_output_chars = _resolve_int(args.max_output_chars, "ARENA_MAX_OUTPUT_CHARS", 12000, 64)
        max_total_tokens = _resolve_int(args.max_total_tokens, "ARENA_MAX_TOTAL_TOKENS", 0, 0)

        if mode == "live":
            required = [
                ("round id", round_id, "--round-id / ARENA_ROUND_ID"),
                ("challenge id", challenge_id, "--challenge-id / ARENA_CHALLENGE_ID"),
                ("gateway URL", gateway_url, "--gateway-url / ARENA_GATEWAY_URL"),
                ("gateway token", gateway_token, "--gateway-token / ARENA_GATEWAY_TOKEN"),
                ("submit URL", submit_url, "--submit-url / ARENA_SUBMIT_URL"),
                ("team token", team_token, "--team-token / ARENA_TEAM_TOKEN"),
            ]
            for label, value, option in required:
                if not value:
                    raise ConfigError(f"{label} is required in live mode: set {option}")

        system_prompt = _pick_prompt(
            args.system_prompt,
            args.system_prompt_file,
            "ARENA_SYSTEM_PROMPT_FILE",
            "ARENA_SYSTEM_PROMPT",
            "system prompt",
            DEFAULT_SYSTEM_PROMPT,
        ) or DEFAULT_SYSTEM_PROMPT
        task_prompt = _pick_prompt(
            args.task_prompt,
            args.task_prompt_file,
            "ARENA_TASK_PROMPT_FILE",
            "ARENA_TASK_PROMPT",
            "task prompt",
            None,
        )
        if task_prompt is None:
            if mode == "mock":
                task_prompt = DEFAULT_MOCK_TASK
            else:
                raise ConfigError(
                    "task prompt is required in live mode: use --task-prompt, "
                    "--task-prompt-file, ARENA_TASK_PROMPT, or ARENA_TASK_PROMPT_FILE"
                )
        if not task_prompt.strip():
            raise ConfigError("task prompt must not be empty")

        if mode == "mock":
            provider: Any = MockProvider(mock_flag)
            submitter: Any = MockSubmitter(mock_flag)
        else:
            provider = GatewayClient(
                gateway_url, token=gateway_token or "", default_timeout=http_timeout
            )
            submitter = ControlPlaneSubmitter(
                submit_url or "",
                team_token or "",
                round_id or "",
                challenge_id or "",
                timeout=http_timeout,
            )

        config = AgentConfig(
            task_prompt=task_prompt,
            system_prompt=system_prompt,
            model=model,
            round_id=round_id or "mock-round",
            challenge_id=challenge_id or "mock-challenge",
            mode=mode,
            workdir=Path(workdir),
            max_steps=max_steps,
            max_wall_seconds=max_wall_seconds,
            command_timeout=command_timeout,
            http_timeout=http_timeout,
            max_output_chars=max_output_chars,
            max_total_tokens=max_total_tokens,
            log_path=Path(log_path),
            result_path=Path(result_path),
        )
        agent = Agent(config=config, provider=provider, submitter=submitter)
        result = agent.run()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("accepted") else 2
    except (ConfigError, ValueError, OSError) as exc:
        print(f"agent_runtime: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
