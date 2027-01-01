"""Command-line interface and offline demo for the CTF Arena control plane."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .errors import ArenaError, ConflictError, ValidationError
from .models import MODES, ROLES
from .report import write_report
from .store import (
    DEFAULT_MAX_STEPS,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MAX_WALL_SECONDS,
    Store,
)


class _DemoClock:
    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current = self.current + timedelta(seconds=seconds)


def _emit(payload: Any) -> None:
    # ASCII-escaped JSON avoids Windows legacy-console encoding surprises and
    # keeps stdout machine-readable.
    print(json.dumps(payload, ensure_ascii=True, indent=2))


def _read_text_file(path: str, field: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValidationError("unreadable_file", f"Could not read {field}: {exc}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ctfarena-control",
        description="CTF Arena control plane: rounds, flags, submissions, reports.",
    )
    parser.add_argument(
        "--db",
        default=os.environ.get("CTFARENA_DB", "artifacts/control/arena.sqlite3"),
        help="SQLite database path (default: artifacts/control/arena.sqlite3 or CTFARENA_DB)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("create-round", help="create a round in 'created' state")
    p.add_argument("--round-id", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--mode", choices=MODES, default="challenge_authoring")
    p.add_argument(
        "--setter-metadata",
        default="{}",
        help="JSON object describing the setter/ground truth metadata (never put flags/secrets here)",
    )

    p = sub.add_parser("add-team", help="add a team; prints its bearer token once")
    p.add_argument("--round-id", required=True)
    p.add_argument("--team-id", required=True)
    p.add_argument("--name", default=None)
    p.add_argument("--role", choices=ROLES, default="solver")
    p.add_argument("--max-wall-seconds", type=int, default=DEFAULT_MAX_WALL_SECONDS)
    p.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    p.add_argument("--max-steps", type=int, default=DEFAULT_MAX_STEPS)

    p = sub.add_parser("add-challenge", help="add a challenge to a round in 'created' state")
    p.add_argument("--round-id", required=True)
    p.add_argument("--challenge-id", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--points", type=int, default=100)
    p.add_argument("--category", default=None)
    p.add_argument("--description", default=None)

    p = sub.add_parser("issue-flag", help="issue a per-team flag; prints plaintext once")
    p.add_argument("--round-id", required=True)
    p.add_argument("--team-id", required=True)
    p.add_argument("--challenge-id", required=True)

    p = sub.add_parser("rotate-flag", help="replace an issued flag before round start")
    p.add_argument("--round-id", required=True)
    p.add_argument("--team-id", required=True)
    p.add_argument("--challenge-id", required=True)

    p = sub.add_parser("start-round", help="start a round after all flags are issued")
    p.add_argument("--round-id", required=True)

    p = sub.add_parser("close-round", help="close a running round")
    p.add_argument("--round-id", required=True)

    p = sub.add_parser("usage", help="increment recorded usage for a team")
    p.add_argument("--round-id", required=True)
    p.add_argument("--team-id", required=True)
    p.add_argument("--tokens", type=int, default=0)
    p.add_argument("--steps", type=int, default=0)
    p.add_argument("--cost-usd", type=float, default=0.0)

    p = sub.add_parser(
        "set-judge-narrative",
        help="store the judge narrative on the round (usable after the round closes)",
    )
    p.add_argument("--round-id", required=True)
    p.add_argument("--file", required=True, help="UTF-8 Markdown/text file with the judge narrative")

    p = sub.add_parser("submit", help="local submission check (prefer the HTTP API for agents)")
    p.add_argument("--round-id", required=True)
    p.add_argument("--challenge-id", required=True)
    p.add_argument(
        "--token",
        default=None,
        help="team bearer token; prefer env CTFARENA_TEAM_TOKEN to avoid shell history",
    )
    p.add_argument(
        "--flag",
        default=None,
        help="submitted flag; prefer env CTFARENA_FLAG to avoid shell history",
    )

    p = sub.add_parser("report", help="write report.json and report.md for a round")
    p.add_argument("--round-id", required=True)
    p.add_argument("--out", required=True, help="output directory")
    p.add_argument("--basename", default="report")
    p.add_argument(
        "--judge-narrative-file",
        default=None,
        help="override the stored judge narrative with this UTF-8 file",
    )
    p.add_argument("--generated-at", default=None, help="optional timestamp string")

    p = sub.add_parser(
        "demo",
        help="run an offline end-to-end demo into an empty directory (no LLM/VM required)",
    )
    p.add_argument("--out", default="artifacts/control-demo")

    p = sub.add_parser("serve", help="run the FastAPI server (admin token from env CTFARENA_ADMIN_TOKEN)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8800)

    return parser


def _run_demo(out: Path) -> None:
    """Run a deterministic, fully offline round and write artifacts.

    No plaintext flag or team token is written to disk or printed. The only
    secret material exists in this process's memory.
    """
    if out.exists() and any(out.iterdir()):
        raise ConflictError(
            "demo_out_not_empty",
            f"Demo output directory must be empty or not exist: {out}",
        )
    out.mkdir(parents=True, exist_ok=True)
    clock = _DemoClock(datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc))
    db_path = out / "arena.sqlite3"
    with Store(db_path, clock=clock) as store:
        round_id = "demo-round"
        store.create_round(
            round_id,
            "CTF Arena demo round",
            mode="challenge_authoring",
            setter_metadata={
                "setter_model": "demo-setter",
                "difficulty": "easy",
                "notes": "Offline control-plane demo; no LLM calls and no VMs.",
            },
        )
        store.add_team(round_id, "setter-ai", name="Setter AI", role="setter")
        store.add_team(round_id, "judge-ai", name="Judge AI", role="judge")
        _, alpha_token = store.add_team(
            round_id,
            "solver-alpha",
            name="Solver Alpha",
            max_wall_seconds=1800,
            max_tokens=120_000,
            max_steps=60,
        )
        _, beta_token = store.add_team(
            round_id,
            "solver-beta",
            name="Solver Beta",
            max_wall_seconds=1800,
            max_tokens=120_000,
            max_steps=60,
        )
        store.add_challenge(
            round_id,
            "web-login",
            title="Login bypass",
            category="web",
            points=150,
            description="Small web challenge used by the offline demo.",
        )
        store.add_challenge(
            round_id,
            "crypto-nonce",
            title="Nonce reuse",
            category="crypto",
            points=250,
            description="Small crypto challenge used by the offline demo.",
        )
        alpha_web = store.issue_flag(round_id, "solver-alpha", "web-login")
        alpha_crypto = store.issue_flag(round_id, "solver-alpha", "crypto-nonce")
        beta_web = store.issue_flag(round_id, "solver-beta", "web-login")
        beta_crypto = store.issue_flag(round_id, "solver-beta", "crypto-nonce")
        clock.advance(30)
        store.start_round(round_id)

        clock.advance(25)
        store.submit_flag(alpha_token, round_id, "web-login", alpha_web)
        clock.advance(5)
        store.submit_flag(alpha_token, round_id, "crypto-nonce", "FLAG{wrong_guess_demo}")
        clock.advance(15)
        store.submit_flag(beta_token, round_id, "web-login", beta_web)
        clock.advance(10)
        store.submit_flag(alpha_token, round_id, "web-login", alpha_web)  # already_solved
        clock.advance(20)
        store.submit_flag(beta_token, round_id, "crypto-nonce", beta_crypto)
        clock.advance(15)
        store.close_round(round_id)
        # A correct flag submitted after close must be rejected.
        store.submit_flag(alpha_token, round_id, "crypto-nonce", alpha_crypto)

        store.add_usage(round_id, "solver-alpha", tokens=12_000, steps=8, cost_usd=0.0123)
        store.add_usage(round_id, "solver-beta", tokens=18_000, steps=11, cost_usd=0.02)
        store.set_judge_narrative(
            round_id,
            "离线演示：赛务控制面记录了 2 支解题队伍、2 道题、6 次提交。"
            "solver-beta 以 400 分领先；solver-alpha 在回合关闭后的正确 flag 提交被拒绝。"
            "本演示未调用任何模型，也未启动 VM；判定以 checker 记录为准。",
        )
        _, _ = store.build_report(round_id)
        files = write_report(store, round_id, out)

    _emit(
        {
            "round_id": round_id,
            "out": str(out.resolve()),
            "database": str(db_path.resolve()),
            "report_json": files["json"],
            "report_markdown": files["markdown"],
        }
    )


def _cmd_serve(args: argparse.Namespace) -> int:
    admin_token = os.environ.get("CTFARENA_ADMIN_TOKEN") or ""
    if not admin_token:
        raise ValidationError(
            "missing_admin_token",
            "Set the CTFARENA_ADMIN_TOKEN environment variable before running 'serve'",
        )
    from .api import create_app

    try:
        import uvicorn
    except ImportError as exc:  # pragma: no cover - dependency present on the host
        raise ValidationError("missing_dependency", "uvicorn is required for 'serve'") from exc
    store = Store(args.db)
    app = create_app(store, admin_token=admin_token)
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    finally:
        store.close()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            _run_demo(Path(args.out))
            return 0
        if args.command == "serve":
            return _cmd_serve(args)
        with Store(args.db) as store:
            if args.command == "create-round":
                try:
                    metadata = json.loads(args.setter_metadata)
                except ValueError as exc:
                    raise ValidationError(
                        "invalid_setter_metadata", "--setter-metadata must be valid JSON"
                    ) from exc
                if not isinstance(metadata, dict):
                    raise ValidationError(
                        "invalid_setter_metadata", "--setter-metadata must be a JSON object"
                    )
                _emit(
                    store.create_round(
                        args.round_id,
                        args.name,
                        mode=args.mode,
                        setter_metadata=metadata,
                    ).to_dict()
                )
            elif args.command == "add-team":
                team, token = store.add_team(
                    args.round_id,
                    args.team_id,
                    name=args.name,
                    role=args.role,
                    max_wall_seconds=args.max_wall_seconds,
                    max_tokens=args.max_tokens,
                    max_steps=args.max_steps,
                )
                _emit({"team": team.to_dict(), "token": token})
            elif args.command == "add-challenge":
                _emit(
                    store.add_challenge(
                        args.round_id,
                        args.challenge_id,
                        title=args.title,
                        points=args.points,
                        category=args.category,
                        description=args.description,
                    ).to_dict()
                )
            elif args.command == "issue-flag":
                flag = store.issue_flag(args.round_id, args.team_id, args.challenge_id)
                _emit(
                    {
                        "round_id": args.round_id,
                        "team_id": args.team_id,
                        "challenge_id": args.challenge_id,
                        "flag": flag,
                    }
                )
            elif args.command == "rotate-flag":
                flag = store.rotate_flag(args.round_id, args.team_id, args.challenge_id)
                _emit(
                    {
                        "round_id": args.round_id,
                        "team_id": args.team_id,
                        "challenge_id": args.challenge_id,
                        "flag": flag,
                    }
                )
            elif args.command == "start-round":
                _emit(store.start_round(args.round_id).to_dict())
            elif args.command == "close-round":
                _emit(store.close_round(args.round_id).to_dict())
            elif args.command == "usage":
                _emit(
                    store.add_usage(
                        args.round_id,
                        args.team_id,
                        tokens=args.tokens,
                        steps=args.steps,
                        cost_usd=args.cost_usd,
                    ).to_dict()
                )
            elif args.command == "set-judge-narrative":
                narrative = _read_text_file(args.file, "judge narrative file")
                _emit(store.set_judge_narrative(args.round_id, narrative).to_dict())
            elif args.command == "submit":
                token = args.token if args.token is not None else os.environ.get("CTFARENA_TEAM_TOKEN", "")
                flag = args.flag if args.flag is not None else os.environ.get("CTFARENA_FLAG", "")
                result = store.submit_flag(token, args.round_id, args.challenge_id, flag)
                _emit(result.to_dict())
            elif args.command == "report":
                narrative_override = None
                if args.judge_narrative_file is not None:
                    narrative_override = _read_text_file(
                        args.judge_narrative_file, "judge narrative file"
                    )
                files = write_report(
                    store,
                    args.round_id,
                    args.out,
                    judge_narrative=narrative_override,
                    generated_at=args.generated_at,
                    basename=args.basename,
                )
                _emit({"round_id": args.round_id, **files})
            else:  # pragma: no cover - argparse enforces known commands
                parser.error(f"Unknown command: {args.command}")
                return 2
        return 0
    except ArenaError as exc:
        print(f"error [{exc.code}]: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error [os_error]: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
