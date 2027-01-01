"""Deterministic report generation for a CTF Arena round.

The report is built only from server-side state: round metadata, challenges,
teams, budgets/usage and the submission ledger. It never receives flag
plaintext or bearer tokens.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from . import SCHEMA_VERSION
from .errors import ValidationError
from .models import Round, SubmissionRecord, Team
from .store import (
    MAX_JUDGE_NARRATIVE_CHARS,
    Store,
    parse_timestamp,
)

_BASENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _cell(value: Any) -> str:
    """Escape an arbitrary value for a Markdown table cell."""
    if value is None:
        return "—"
    text = str(value)
    text = text.replace("\\", "\\\\").replace("|", "\\|")
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")
    return text


def _line(value: Any) -> str:
    """Escape a value used in a Markdown bullet line."""
    return str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")


def _elapsed_seconds(started_at: str | None, submitted_at: str) -> float | None:
    if started_at is None:
        return None
    delta = (parse_timestamp(submitted_at) - parse_timestamp(started_at)).total_seconds()
    return round(max(0.0, delta), 3)


def _build_solver_entry(
    team: Team,
    round_obj: Round,
    challenges: list[dict[str, Any]],
    accepted_by_key: dict[tuple[str, str], SubmissionRecord],
    submissions: list[SubmissionRecord],
) -> dict[str, Any]:
    solves: list[dict[str, Any]] = []
    total_points = 0
    solved_count = 0
    total_solve_seconds = 0.0
    for challenge in challenges:
        record = accepted_by_key.get((team.id, challenge["id"]))
        if record is None:
            solves.append(
                {
                    "challenge_id": challenge["id"],
                    "solved": False,
                    "points_awarded": 0,
                }
            )
            continue
        solved_count += 1
        total_points += record.points_awarded
        elapsed = _elapsed_seconds(round_obj.started_at, record.submitted_at)
        if elapsed is not None:
            total_solve_seconds += elapsed
        solves.append(
            {
                "challenge_id": challenge["id"],
                "solved": True,
                "solve_id": record.id,
                "submitted_at": record.submitted_at,
                "elapsed_seconds": elapsed,
                "points_awarded": record.points_awarded,
            }
        )

    # Points and solve count come from the authoritative ledger, not from a
    # client-supplied statistic.
    ledger_points = sum(rec.points_awarded for rec in submissions if rec.team_id == team.id)
    if ledger_points != total_points:
        total_points = ledger_points
    return {
        "team_id": team.id,
        "name": team.name,
        "budget": {
            "max_wall_seconds": team.max_wall_seconds,
            "max_tokens": team.max_tokens,
            "max_steps": team.max_steps,
        },
        "usage": {
            "tokens": team.tokens_used,
            "steps": team.steps_used,
            "cost_usd": round(float(team.cost_usd), 6),
        },
        "over_budget": {
            "tokens": team.tokens_used > team.max_tokens,
            "steps": team.steps_used > team.max_steps,
        },
        "total_points": total_points,
        "solved_count": solved_count,
        "total_solve_seconds": round(total_solve_seconds, 3),
        "solves": solves,
    }


def _collect(
    store: Store,
    round_id: str,
    *,
    judge_narrative: str | None,
    generated_at: str | None,
) -> dict[str, Any]:
    round_obj = store.get_round(round_id)
    challenges = store.list_challenges(round_id)
    teams = store.list_teams(round_id)
    submissions = store.list_submissions(round_id)

    narrative = round_obj.judge_narrative if judge_narrative is None else judge_narrative
    if narrative is not None:
        if not isinstance(narrative, str) or len(narrative) > MAX_JUDGE_NARRATIVE_CHARS:
            raise ValidationError(
                "invalid_judge_narrative",
                f"judge narrative must be a string of at most {MAX_JUDGE_NARRATIVE_CHARS} characters",
            )
    if generated_at is not None and not isinstance(generated_at, str):
        raise ValidationError("invalid_generated_at", "generated_at must be a string or null")

    challenge_dicts = [
        {
            "id": challenge.id,
            "title": challenge.title,
            "category": challenge.category,
            "points": challenge.points,
        }
        for challenge in challenges
    ]
    solvers = sorted((team for team in teams if team.role == "solver"), key=lambda team: team.id)
    accepted_by_key: dict[tuple[str, str], SubmissionRecord] = {}
    for record in submissions:
        if record.reason == "accepted":
            accepted_by_key.setdefault((record.team_id, record.challenge_id), record)

    solver_entries = [
        _build_solver_entry(team, round_obj, challenge_dicts, accepted_by_key, submissions)
        for team in solvers
    ]
    ordered_for_leaderboard = sorted(
        solver_entries,
        key=lambda entry: (-entry["total_points"], entry["total_solve_seconds"], entry["team_id"]),
    )
    leaderboard: list[dict[str, Any]] = []
    for rank, entry in enumerate(ordered_for_leaderboard, start=1):
        leaderboard.append(
            {
                "rank": rank,
                "team_id": entry["team_id"],
                "name": entry["name"],
                "total_points": entry["total_points"],
                "solved_count": entry["solved_count"],
                "total_solve_seconds": entry["total_solve_seconds"],
                "tokens": entry["usage"]["tokens"],
                "steps": entry["usage"]["steps"],
                "cost_usd": entry["usage"]["cost_usd"],
            }
        )

    reasons = Counter(record.reason for record in submissions)
    summary = {
        "solver_teams": len(solver_entries),
        "challenges": len(challenge_dicts),
        "total_submissions": len(submissions),
        "submissions_by_reason": {reason: reasons[reason] for reason in sorted(reasons)},
        "points_awarded": sum(record.points_awarded for record in submissions),
    }
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "round": {
            "id": round_obj.id,
            "name": round_obj.name,
            "mode": round_obj.mode,
            "status": round_obj.status,
            "created_at": round_obj.created_at,
            "started_at": round_obj.started_at,
            "closed_at": round_obj.closed_at,
            "setter_metadata": round_obj.setter_metadata,
        },
        "summary": summary,
        "challenges": challenge_dicts,
        "leaderboard": leaderboard,
        "solvers": solver_entries,
        "submissions": [record.to_dict() for record in submissions],
        "judge": {
            "narrative": narrative,
            "narrative_provided": narrative is not None,
        },
    }
    if generated_at is not None:
        report["generated_at"] = generated_at
    return report


def _render_markdown(report: dict[str, Any]) -> str:
    round_info = report["round"]
    summary = report["summary"]
    lines: list[str] = []
    lines.append("# CTF Arena 赛务报告")
    lines.append("")
    lines.append(f"- 回合：`{round_info['id']}` — {_line(round_info['name'])}")
    lines.append(f"- 模式：`{round_info['mode']}`；状态：`{round_info['status']}`")
    lines.append(
        f"- 创建：{round_info['created_at']}；开始：{round_info['started_at'] or '—'}；"
        f"结束：{round_info['closed_at'] or '—'}"
    )
    if "generated_at" in report:
        lines.append(f"- 报告生成时间：{report['generated_at']}")
    lines.append("")
    lines.append("## 概要")
    lines.append("")
    lines.append("| 指标 | 值 |")
    lines.append("|---|---|")
    lines.append(f"| 解题队伍数 | {_cell(summary['solver_teams'])} |")
    lines.append(f"| 题目数 | {_cell(summary['challenges'])} |")
    lines.append(f"| 提交总数 | {_cell(summary['total_submissions'])} |")
    lines.append(f"| 已发放积分 | {_cell(summary['points_awarded'])} |")
    reason_text = (
        "；".join(f"{reason}={count}" for reason, count in summary["submissions_by_reason"].items())
        if summary["submissions_by_reason"]
        else "—"
    )
    lines.append(f"| 提交原因分布 | {_cell(reason_text)} |")
    lines.append("")

    lines.append("## 题目")
    lines.append("")
    challenges = report["challenges"]
    if not challenges:
        lines.append("（无题目）")
    else:
        lines.append("| 题目 ID | 标题 | 分类 | 分值 |")
        lines.append("|---|---|---|---|")
        for challenge in challenges:
            lines.append(
                f"| `{_cell(challenge['id'])}` | {_cell(challenge['title'])} | "
                f"{_cell(challenge['category'])} | {_cell(challenge['points'])} |"
            )
    lines.append("")

    lines.append("## 排行榜")
    lines.append("")
    leaderboard = report["leaderboard"]
    if not leaderboard:
        lines.append("（无解题队伍）")
    else:
        lines.append("| 排名 | 队伍 | 积分 | 解题数 | 总解题用时（秒） | tokens | steps | cost_usd |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for entry in leaderboard:
            lines.append(
                f"| {entry['rank']} | `{_cell(entry['team_id'])}` {_cell(entry['name'])} | "
                f"{entry['total_points']} | {entry['solved_count']} | {entry['total_solve_seconds']:.3f} | "
                f"{entry['tokens']} | {entry['steps']} | {entry['cost_usd']:.6f} |"
            )
    lines.append("")

    lines.append("## 解题队伍明细")
    lines.append("")
    solvers = report["solvers"]
    if not solvers:
        lines.append("（无解题队伍）")
    for solver in solvers:
        lines.append(f"### `{solver['team_id']}` — {_line(solver['name'])}")
        lines.append("")
        lines.append(
            f"- 积分：{solver['total_points']}；解题数：{solver['solved_count']}；"
            f"总解题用时：{solver['total_solve_seconds']:.3f} 秒"
        )
        budget = solver["budget"]
        usage = solver["usage"]
        lines.append(
            f"- 预算：wall={budget['max_wall_seconds']}s，tokens={budget['max_tokens']}，"
            f"steps={budget['max_steps']}"
        )
        lines.append(
            f"- 用量：tokens={usage['tokens']}，steps={usage['steps']}，"
            f"cost_usd={usage['cost_usd']:.6f}"
        )
        exceeded = [name for name, flag in solver["over_budget"].items() if flag]
        lines.append(f"- 用量超预算：{', '.join(exceeded) if exceeded else '无'}")
        lines.append("- 逐题结果：")
        for solve in solver["solves"]:
            if solve["solved"]:
                lines.append(
                    f"  - `{solve['challenge_id']}`：已解出，首解提交 #{solve['solve_id']}，"
                    f"用时 {solve['elapsed_seconds']:.3f} 秒，得分 {solve['points_awarded']}"
                )
            else:
                lines.append(f"  - `{solve['challenge_id']}`：未解出")
        lines.append("")

    lines.append("## 提交审计")
    lines.append("")
    submissions = report["submissions"]
    if not submissions:
        lines.append("（暂无提交）")
    else:
        lines.append("| # | 队伍 | 题目 | 提交时间（UTC） | accepted | reason | 得分 |")
        lines.append("|---|---|---|---|---|---|---|")
        for record in submissions:
            lines.append(
                f"| {record['id']} | `{_cell(record['team_id'])}` | `{_cell(record['challenge_id'])}` | "
                f"{_cell(record['submitted_at'])} | {str(record['accepted']).lower()} | "
                f"{_cell(record['reason'])} | {record['points_awarded']} |"
            )
    lines.append("")

    lines.append("## 裁判叙述")
    lines.append("")
    judge = report["judge"]
    if judge["narrative"] is None:
        lines.append("_（裁判尚未提交叙述。）_")
    else:
        lines.append(judge["narrative"])
    lines.append("")
    return "\n".join(lines)


def build_report(
    store: Store,
    round_id: str,
    judge_narrative: str | None = None,
    generated_at: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Return ``(report_dict, markdown)`` for a round.

    Without ``generated_at`` the output is deterministic for the same database
    state and is safe to compare byte-for-byte in tests.
    """
    report = _collect(
        store,
        round_id,
        judge_narrative=judge_narrative,
        generated_at=generated_at,
    )
    return report, _render_markdown(report)


def write_report(
    store: Store,
    round_id: str,
    out_dir: str | Path,
    *,
    judge_narrative: str | None = None,
    generated_at: str | None = None,
    basename: str = "report",
) -> dict[str, str]:
    """Write ``<basename>.json`` and ``<basename>.md``; return their paths."""
    if not isinstance(basename, str) or not _BASENAME_RE.fullmatch(basename):
        raise ValidationError(
            "invalid_basename",
            "basename must be 1-64 characters of letters, digits, '_', '.', '-'",
        )
    report, markdown = build_report(
        store,
        round_id,
        judge_narrative=judge_narrative,
        generated_at=generated_at,
    )
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / f"{basename}.json"
    markdown_path = directory / f"{basename}.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    markdown_path.write_text(markdown, encoding="utf-8")
    return {"json": str(json_path), "markdown": str(markdown_path)}
