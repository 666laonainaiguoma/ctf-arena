"""FastAPI backend for the CTF Arena local console.

The console is a local admin tool. It reads round databases and evidence files
under artifacts/rounds, shows them in a browser, and lets the operator configure
a separate OpenAI-compatible or Ollama API profile for the setter, each solver
and the judge. API keys are write-only from the browser's perspective: they are
stored per role under artifacts/console/ and are never returned by an endpoint.
"""

from __future__ import annotations

import json
import re
import socket
import sqlite3
import subprocess
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .ai_profiles import (
    ROLE_BY_ID,
    ProfileError,
    apply_profiles_to_round,
    load_profiles,
    public_roles,
    read_key,
    save_role_profiles,
    summarize_gateway_config,
    validate_role_settings,
)


ROOT = Path(__file__).resolve().parents[1]
ROUNDS_DIR = ROOT / "artifacts" / "rounds"
CONSOLE_DIR = ROOT / "artifacts" / "console"
BACKUP_DIR = CONSOLE_DIR / "backups"
STATIC_DIR = Path(__file__).resolve().parent / "static"
ROUND_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class RoleSettingsPayload(BaseModel):
    id: str
    provider: str = "openai_compatible"
    base_url: str = ""
    model: str = ""
    timeout_seconds: int = 180
    api_key: str | None = None
    clear_key: bool = False


class SettingsPayload(BaseModel):
    roles: list[RoleSettingsPayload] = Field(default_factory=list)
    apply_rounds: list[str] = Field(default_factory=list)


class RoleTestPayload(BaseModel):
    role: str
    provider: str = "openai_compatible"
    base_url: str = ""
    model: str = ""
    timeout_seconds: int = 180
    api_key: str | None = None


def _read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except Exception:
        return ""


def _round_dirs() -> list[Path]:
    if not ROUNDS_DIR.exists():
        return []
    return sorted(
        [p for p in ROUNDS_DIR.iterdir() if p.is_dir() and ROUND_ID_RE.fullmatch(p.name)],
        key=lambda p: p.name,
    )


def _round_dir_for(round_id: str) -> Path:
    if not isinstance(round_id, str) or not ROUND_ID_RE.fullmatch(round_id):
        raise HTTPException(status_code=404, detail="回合不存在")
    base = ROUNDS_DIR.resolve()
    candidate = (ROUNDS_DIR / round_id).resolve()
    if candidate.parent != base or not (candidate / "control" / "arena.sqlite3").exists():
        raise HTTPException(status_code=404, detail="回合不存在")
    return candidate


def _db_connect(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path.as_posix()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error:
        conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _leaderboard(teams: list[dict[str, Any]], submissions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    points: dict[str, int] = defaultdict(int)
    solves: dict[str, int] = defaultdict(int)
    first_solve: dict[str, str | None] = {}
    for sub in submissions:
        tid = sub.get("team_id")
        if not sub.get("accepted"):
            continue
        if sub.get("points_awarded"):
            points[tid] += int(sub["points_awarded"])
            solves[tid] += 1
        if tid not in first_solve or (sub.get("submitted_at") or "") < (first_solve[tid] or "9999"):
            first_solve[tid] = sub.get("submitted_at")
    rows = []
    for team in teams:
        if team.get("role") != "solver":
            continue
        tid = team["id"]
        rows.append(
            {
                "team_id": tid,
                "name": team.get("name") or tid,
                "points": points.get(tid, 0),
                "solved": solves.get(tid, 0),
                "first_solve_at": first_solve.get(tid),
                "tokens_used": team.get("tokens_used", 0),
                "steps_used": team.get("steps_used", 0),
                "max_tokens": team.get("max_tokens"),
                "max_steps": team.get("max_steps"),
                "max_wall_seconds": team.get("max_wall_seconds"),
            }
        )
    rows.sort(key=lambda row: (-int(row["points"]), row["first_solve_at"] or "9999", row["team_id"]))
    for index, row in enumerate(rows, 1):
        row["rank"] = index
    return rows


def _load_round_db(rdir: Path) -> dict[str, Any]:
    db_path = rdir / "control" / "arena.sqlite3"
    if not db_path.exists():
        raise HTTPException(status_code=404, detail="回合数据库不存在")
    conn = _db_connect(db_path)
    try:
        round_row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rdir.name,)).fetchone()
        if round_row is None:
            round_row = conn.execute("SELECT * FROM rounds ORDER BY created_at LIMIT 1").fetchone()
        if round_row is None:
            raise HTTPException(status_code=404, detail="回合不存在")
        round_id = round_row["id"]
        team_rows = conn.execute(
            "SELECT id, name, role, max_wall_seconds, max_tokens, max_steps, tokens_used, steps_used, cost_usd, created_at FROM teams WHERE round_id=? ORDER BY id",
            (round_id,),
        ).fetchall()
        challenge_rows = conn.execute(
            "SELECT id, title, category, description, points, created_at FROM challenges WHERE round_id=? ORDER BY id",
            (round_id,),
        ).fetchall()
        submission_rows = conn.execute(
            "SELECT id, team_id, challenge_id, submitted_at, accepted, reason, points_awarded FROM submissions WHERE round_id=? ORDER BY id",
            (round_id,),
        ).fetchall()
    finally:
        conn.close()
    round_data = dict(round_row)
    try:
        round_data["setter_metadata"] = json.loads(round_data.get("setter_metadata") or "{}")
    except Exception:
        round_data["setter_metadata"] = {}
    teams = [dict(row) for row in team_rows]
    challenges = [dict(row) for row in challenge_rows]
    submissions = [dict(row) for row in submission_rows]
    return {
        "round": round_data,
        "teams": teams,
        "challenges": challenges,
        "submissions": submissions,
        "leaderboard": _leaderboard(teams, submissions),
    }


def _isolation_data(rdir: Path) -> dict[str, Any] | None:
    data = _read_json(rdir / "isolation" / "summary.json", None)
    if isinstance(data, dict):
        return data
    # Also support final-file-only evidence layouts.
    summary: dict[str, Any] = {}
    for sid in ("a", "b", "c"):
        for name in (f"solver-{sid}-final.json", f"solver-{sid}.json"):
            candidate = rdir / "isolation" / name
            if candidate.exists():
                raw = _read_json(candidate, None)
                if isinstance(raw, dict):
                    summary[sid] = {"all_expected": raw.get("all_expected"), "checks": raw.get("checks", {})}
                break
    return summary or None


def _gateway_usage(rdir: Path) -> list[dict[str, Any]]:
    result = []
    gateway_dir = rdir / "gateway"
    if not gateway_dir.exists():
        return result
    for path in sorted(gateway_dir.glob("audit*.jsonl")):
        teams_usage: dict[str, dict[str, int]] = {}
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except Exception:
            continue
        for line in lines:
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except Exception:
                continue
            tid = entry.get("team_id")
            if not tid:
                continue
            item = teams_usage.setdefault(str(tid), {"requests": 0, "ok": 0, "total_tokens": 0})
            item["requests"] += 1
            item["ok"] += int(entry.get("status") == 200)
            item["total_tokens"] += int((entry.get("usage") or {}).get("total_tokens") or 0)
        result.append({"file": path.name, "teams": teams_usage})
    return result


def _design_data(rdir: Path) -> dict[str, Any] | None:
    data = _read_json(rdir / "challenge_design.json", None)
    if not isinstance(data, dict):
        return None
    return {key: data.get(key) for key in ("title", "description", "hints", "transforms", "difficulty", "note") if key in data}


def _round_summary(rdir: Path) -> dict[str, Any] | None:
    try:
        data = _load_round_db(rdir)
    except HTTPException:
        return None
    rnd = data["round"]
    challenge = data["challenges"][0] if data["challenges"] else None
    accepted = [s for s in data["submissions"] if s.get("accepted")]
    return {
        "round_id": rnd.get("id"),
        "name": rnd.get("name"),
        "mode": rnd.get("mode"),
        "status": rnd.get("status"),
        "created_at": rnd.get("created_at"),
        "started_at": rnd.get("started_at"),
        "closed_at": rnd.get("closed_at"),
        "challenge": challenge,
        "solver_count": len([t for t in data["teams"] if t.get("role") == "solver"]),
        "team_count": len(data["teams"]),
        "submission_count": len(data["submissions"]),
        "accepted_count": len(accepted),
        "leaderboard": data["leaderboard"],
        "has_design": (rdir / "challenge_design.json").exists(),
        "has_report": (rdir / "report" / "report.md").exists(),
        "has_isolation": _isolation_data(rdir) is not None,
        "has_judge": bool(rnd.get("judge_narrative")) or (rdir / "judge" / "narrative.md").exists(),
    }


def _settings_summary() -> dict[str, Any]:
    configs = []
    for rdir in _round_dirs():
        cfg_path = rdir / "gateway" / "config.json"
        data = _read_json(cfg_path, None)
        if not isinstance(data, dict):
            continue
        configs.append(summarize_gateway_config(rdir.name, cfg_path, data))
    data = load_profiles(CONSOLE_DIR)
    return {
        "roles": public_roles(CONSOLE_DIR),
        "gateway_configs": configs,
        "updated_at": data.get("updated_at"),
    }


def _run_powershell(command: str, timeout: float = 12.0) -> str:
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return completed.stdout.strip()


def _environment_data() -> dict[str, Any]:
    data: dict[str, Any] = {
        "vms": [],
        "switches": [],
        "ports": {},
        "hyperv_error": None,
        "readiness": _read_json(ROOT / "artifacts" / "readiness.json", None),
    }
    ps = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "$vms=@(Get-VM | Where-Object {$_.Name -like 'arena-*'} | ForEach-Object {"
        " [pscustomobject]@{name=$_.Name; state=[string]$_.State} }); "
        "$sw=@(Get-VMSwitch | Where-Object {$_.Name -like 'Arena-*'} | ForEach-Object {"
        " [pscustomobject]@{name=$_.Name; type=[string]$_.SwitchType} }); "
        "@{vms=$vms; switches=$sw} | ConvertTo-Json -Depth 4 -Compress"
    )
    try:
        out = _run_powershell(ps, timeout=15)
        if out:
            parsed = json.loads(out)
            vms = parsed.get("vms") or []
            switches = parsed.get("switches") or []
            data["vms"] = vms if isinstance(vms, list) else [vms]
            data["switches"] = switches if isinstance(switches, list) else [switches]
    except Exception as exc:  # noqa: BLE001
        data["hyperv_error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
    # Probe the three host service ports with a short socket timeout.
    ports = {"gateway_8080": ("172.31.10.1", 8080), "control_8081": ("172.31.10.1", 8081), "ollama_11434": ("127.0.0.1", 11434)}
    for key, (host, port) in ports.items():
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.35)
        try:
            sock.connect((host, port))
            data["ports"][key] = True
        except OSError:
            data["ports"][key] = False
        finally:
            sock.close()
    return data


app = FastAPI(title="CTF Arena Console", version=__version__, docs_url=None, redoc_url=None)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def no_cache_frontend(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def index() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=500, detail="console frontend is missing")
    return FileResponse(index_path, headers={"Cache-Control": "no-store"})


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "ctf-arena-console", "version": __version__}


@app.get("/api/rounds")
def rounds() -> dict[str, Any]:
    items = []
    for rdir in _round_dirs():
        summary = _round_summary(rdir)
        if summary is not None:
            items.append(summary)
    return {"rounds": items}


@app.get("/api/rounds/{round_id}")
def round_detail(round_id: str) -> dict[str, Any]:
    rdir = _round_dir_for(round_id)
    data = _load_round_db(rdir)
    rnd = data["round"]
    narrative = (rnd.get("judge_narrative") or "").strip()
    if not narrative:
        narrative = _read_text(rdir / "judge" / "narrative.md").strip()
    report_md = _read_text(rdir / "report" / "report.md")
    return {
        "round": rnd,
        "teams": data["teams"],
        "challenges": data["challenges"],
        "submissions": data["submissions"],
        "leaderboard": data["leaderboard"],
        "isolation": _isolation_data(rdir),
        "gateway_usage": _gateway_usage(rdir),
        "design": _design_data(rdir),
        "judge_narrative": narrative,
        "report_markdown": report_md,
        "artifacts": {
            "report_md": "report/report.md" if report_md else None,
            "facts": "judge/facts.txt" if (rdir / "judge" / "facts.txt").exists() else None,
            "isolation": "isolation/summary.json" if (rdir / "isolation" / "summary.json").exists() else None,
            "design": "challenge_design.json" if (rdir / "challenge_design.json").exists() else None,
        },
    }


@app.get("/api/environment")
def environment() -> dict[str, Any]:
    return _environment_data()


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return _settings_summary()


@app.post("/api/settings/test")
def test_settings(payload: RoleTestPayload) -> dict[str, Any]:
    role = (payload.role or "").strip()
    if role not in ROLE_BY_ID:
        raise HTTPException(status_code=400, detail="未知角色")
    try:
        config = validate_role_settings(
            provider=payload.provider,
            base_url=payload.base_url,
            model=payload.model,
            timeout_seconds=payload.timeout_seconds,
            api_key=payload.api_key,
        )
    except ProfileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    api_key = config["api_key"] or read_key(CONSOLE_DIR, role)
    headers = {"content-type": "application/json", "accept": "application/json"}
    if config["provider"] == "openai_compatible" and api_key:
        headers["authorization"] = f"Bearer {api_key}"
    body = {
        "model": config["model"],
        "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
        "stream": False,
        "temperature": 0,
        "max_tokens": 8,
    }
    url = config["base_url"].rstrip("/") + "/chat/completions"
    started = time.monotonic()
    try:
        with httpx.Client(timeout=float(config["timeout_seconds"]), trust_env=False) as client:
            response = client.post(url, headers=headers, json=body)
        elapsed_ms = round((time.monotonic() - started) * 1000, 1)
        if response.status_code >= 400:
            message = _safe_error_text(response)
            return {"ok": False, "role": role, "status": response.status_code, "latency_ms": elapsed_ms, "error": message}
        try:
            data = response.json()
        except ValueError:
            return {"ok": False, "role": role, "status": response.status_code, "latency_ms": elapsed_ms, "error": "上游返回的不是 JSON（请检查 Base URL 是否以 /v1 结尾）"}
        choices = data.get("choices") if isinstance(data, dict) else None
        if not choices:
            return {"ok": False, "role": role, "status": response.status_code, "latency_ms": elapsed_ms, "error": "上游响应中没有 choices（请检查模型名和接口类型）"}
        message_obj = (choices[0] or {}).get("message") or {}
        reply = str(message_obj.get("content") or message_obj.get("reasoning") or "").strip()
        usage = data.get("usage") if isinstance(data, dict) else None
        return {
            "ok": True,
            "role": role,
            "status": response.status_code,
            "latency_ms": elapsed_ms,
            "model": data.get("model") or config["model"],
            "reply_preview": reply[:160],
            "usage": usage if isinstance(usage, dict) else None,
        }
    except httpx.TimeoutException:
        elapsed_ms = round((time.monotonic() - started) * 1000, 1)
        return {"ok": False, "role": role, "latency_ms": elapsed_ms, "error": f"连接超时（{config['timeout_seconds']} 秒）"}
    except httpx.RequestError as exc:
        elapsed_ms = round((time.monotonic() - started) * 1000, 1)
        return {"ok": False, "role": role, "latency_ms": elapsed_ms, "error": f"无法连接上游：{type(exc).__name__}: {str(exc)[:200]}"}


def _safe_error_text(response: httpx.Response) -> str:
    # Upstream error bodies can be useful, but never echo headers or tokens.
    text = ""
    try:
        data = response.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                text = str(err.get("message") or "")
            elif err:
                text = str(err)
    except Exception:
        pass
    if not text:
        text = response.text[:260]
    return text.replace("\n", " ")[:320] or f"HTTP {response.status_code}"


@app.post("/api/settings/save")
def save_settings(payload: SettingsPayload) -> dict[str, Any]:
    if not payload.roles:
        raise HTTPException(status_code=400, detail="没有可保存的角色配置")
    updates: dict[str, dict[str, Any]] = {}
    for item in payload.roles:
        role = (item.id or "").strip()
        if role not in ROLE_BY_ID:
            raise HTTPException(status_code=400, detail=f"未知角色：{role}")
        if role in updates:
            raise HTTPException(status_code=400, detail=f"重复的角色：{role}")
        try:
            updates[role] = validate_role_settings(
                provider=item.provider,
                base_url=item.base_url,
                model=item.model,
                timeout_seconds=item.timeout_seconds,
                api_key=item.api_key,
                clear_key=item.clear_key,
            )
        except ProfileError as exc:
            label = ROLE_BY_ID[role]["label"]
            raise HTTPException(status_code=400, detail=f"{label}：{exc}") from exc
    try:
        save_role_profiles(CONSOLE_DIR, updates)
    except ProfileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    profiles = load_profiles(CONSOLE_DIR)["roles"]
    applied: list[str] = []
    applied_roles: dict[str, Any] = {}
    backups: list[str] = []
    ignored: list[str] = []
    known_rounds = [rdir.name for rdir in _round_dirs()]
    for round_id in dict.fromkeys(payload.apply_rounds or []):
        if round_id not in known_rounds:
            ignored.append(round_id)
            continue
        try:
            result = apply_profiles_to_round(ROUNDS_DIR / round_id, CONSOLE_DIR, profiles, BACKUP_DIR)
        except ProfileError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"角色配置已保存，但应用到 {round_id} 失败：{exc}",
            ) from exc
        if not result.get("changed"):
            ignored.append(round_id)
            continue
        applied.append(round_id)
        applied_roles[round_id] = result.get("roles", {})
        backup = result.get("backup")
        if backup:
            try:
                backups.append(str(Path(backup).resolve().relative_to(ROOT)))
            except ValueError:
                backups.append(str(backup))
    message = "角色 AI 配置已保存"
    if applied:
        message += f"；已应用到 {'、'.join(applied)}，对应网关需重启后生效"
    return {
        "ok": True,
        "roles": public_roles(CONSOLE_DIR),
        "applied_rounds": applied,
        "applied_roles": applied_roles,
        "backups": backups,
        "ignored_rounds": ignored,
        "restart_required": bool(applied),
        "message": message,
    }
