"""Per-role AI profiles, key storage, and per-role gateway configuration.

Roles map to control-plane teams and gateway upstreams:

    setter    -> setter-ai  -> console_setter
    solver-a  -> solver-a   -> console_solver_a
    solver-b  -> solver-b   -> console_solver_b
    judge     -> judge-ai   -> console_judge

Each role keeps its own provider, Base URL, model, timeout and (optional) API
key. Applying profiles to a round writes one upstream per role and rewrites the
team's ``allowed_upstreams``/``allowed_models``.

Solver, setter and judge VMs have their model name baked into cloud-init. The
gateway's upstream-level ``model_map`` lets a team keep asking for its original
model name while the gateway forwards a different model to the role's upstream,
so re-pointing a role does not require recreating VMs.
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]

ROLE_SPECS: tuple[dict[str, str], ...] = (
    {
        "id": "setter",
        "label": "AI 设局者",
        "team_id": "setter-ai",
        "upstream": "console_setter",
        "description": "读取任务并写出 challenge.json 的 AI 设局者（arena-setter VM）",
    },
    {
        "id": "solver-a",
        "label": "解题者 A",
        "team_id": "solver-a",
        "upstream": "console_solver_a",
        "description": "隔离 VM arena-solver-a 中的解题 AI",
    },
    {
        "id": "solver-b",
        "label": "解题者 B",
        "team_id": "solver-b",
        "upstream": "console_solver_b",
        "description": "隔离 VM arena-solver-b 中的解题 AI",
    },
    {
        "id": "judge",
        "label": "独立裁判",
        "team_id": "judge-ai",
        "upstream": "console_judge",
        "description": "读取确定性事实并撰写裁决报告的独立裁判（arena-judge VM）",
    },
)
ROLE_IDS = tuple(spec["id"] for spec in ROLE_SPECS)
ROLE_BY_ID = {spec["id"]: spec for spec in ROLE_SPECS}

DEFAULT_PROFILE: dict[str, Any] = {
    "provider": "ollama",
    "base_url": "http://127.0.0.1:11434/v1",
    "model": "qwen3:8b",
    "timeout_seconds": 300,
}

PROFILES_FILENAME = "api_profiles.json"
LEGACY_PROFILE_FILENAME = "api_profile.json"
LEGACY_KEY_FILENAME = "api_key.txt"
KEYS_DIRNAME = "keys"
CONSOLE_UPSTREAM_PREFIX = "console_"

_ENV_MODEL_RE = re.compile(r"^\s*ARENA_MODEL\s*=\s*(.+?)\s*$", re.MULTILINE)


class ProfileError(ValueError):
    """Raised when console AI profile input or a generated gateway config is invalid."""


def _read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def profiles_path(console_dir: Path) -> Path:
    return Path(console_dir) / PROFILES_FILENAME


def keys_dir(console_dir: Path) -> Path:
    return Path(console_dir) / KEYS_DIRNAME


def key_path(console_dir: Path, role: str) -> Path:
    return keys_dir(console_dir) / f"{role}.txt"


def normalize_base_url(raw: str) -> str:
    if not isinstance(raw, str):
        raise ProfileError("Base URL 必须是字符串")
    value = raw.strip().rstrip("/")
    if value.endswith("/chat/completions"):
        value = value[: -len("/chat/completions")].rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ProfileError("Base URL 必须是 http:// 或 https:// 开头的完整地址")
    if len(value) > 2048:
        raise ProfileError("Base URL 过长")
    if parsed.path in ("", "/"):
        value += "/v1"
    return value


def normalize_text(value: str, name: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ProfileError(f"{name} 必须是字符串")
    clean = value.strip()
    if not clean:
        raise ProfileError(f"{name} 不能为空")
    if len(clean) > maximum:
        raise ProfileError(f"{name} 过长")
    if any(ch in clean for ch in "\r\n\x00"):
        raise ProfileError(f"{name} 不能包含换行或 NUL")
    return clean


def validate_role_settings(
    *,
    provider: str,
    base_url: str,
    model: str,
    timeout_seconds: int,
    api_key: str | None = None,
    clear_key: bool = False,
) -> dict[str, Any]:
    """Validate browser input for one role and return a clean update record."""

    clean_provider = (provider or "").strip().lower()
    if clean_provider not in ("openai_compatible", "ollama"):
        raise ProfileError("不支持的接口类型")
    clean_base_url = normalize_base_url(base_url)
    clean_model = normalize_text(model, "模型名", 200)
    try:
        clean_timeout = int(timeout_seconds)
    except Exception as exc:  # noqa: BLE001
        raise ProfileError("超时时间必须是整数") from exc
    if not 10 <= clean_timeout <= 600:
        raise ProfileError("超时时间必须在 10 到 600 秒之间")
    clean_key: str | None = None
    if api_key is not None:
        if not isinstance(api_key, str):
            raise ProfileError("API Key 格式不正确")
        clean_key = api_key.strip()
        if len(clean_key) > 4096 or any(ch in clean_key for ch in "\r\n\x00"):
            raise ProfileError("API Key 格式不正确")
        if not clean_key:
            clean_key = None
    clear = bool(clear_key)
    if clear and clean_key:
        raise ProfileError("不能同时填写 API Key 和选择清除 Key")
    return {
        "provider": clean_provider,
        "base_url": clean_base_url,
        "model": clean_model,
        "timeout_seconds": clean_timeout,
        "api_key": clean_key,
        "clear_key": clear,
    }


def _coerce_stored_profile(raw: Any) -> dict[str, Any]:
    profile = dict(DEFAULT_PROFILE)
    if not isinstance(raw, dict):
        return profile
    provider = str(raw.get("provider") or "").strip().lower()
    if provider in ("ollama", "openai_compatible"):
        profile["provider"] = provider
    base = raw.get("base_url")
    if isinstance(base, str) and base.strip():
        try:
            profile["base_url"] = normalize_base_url(base)
        except ProfileError:
            pass
    model = raw.get("model")
    if isinstance(model, str) and model.strip() and len(model.strip()) <= 200:
        profile["model"] = model.strip()
    try:
        timeout = int(raw.get("timeout_seconds", profile["timeout_seconds"]))
    except Exception:  # noqa: BLE001
        timeout = profile["timeout_seconds"]
    if 10 <= timeout <= 600:
        profile["timeout_seconds"] = timeout
    return profile


def load_profiles(console_dir: Path) -> dict[str, Any]:
    """Load per-role profiles, falling back to the legacy single profile."""

    console_dir = Path(console_dir)
    stored = _read_json(profiles_path(console_dir), None)
    updated_at: str | None = None
    if isinstance(stored, dict) and isinstance(stored.get("roles"), dict):
        roles = {role_id: _coerce_stored_profile(stored["roles"].get(role_id)) for role_id in ROLE_IDS}
        if isinstance(stored.get("updated_at"), str):
            updated_at = stored["updated_at"]
    else:
        legacy = _read_json(console_dir / LEGACY_PROFILE_FILENAME, None)
        base = _coerce_stored_profile(legacy) if isinstance(legacy, dict) else dict(DEFAULT_PROFILE)
        roles = {role_id: dict(base) for role_id in ROLE_IDS}
    return {"roles": roles, "updated_at": updated_at}


def _read_key_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def read_key(console_dir: Path, role: str) -> str:
    """Return the API key for a role; never exposed by an HTTP endpoint."""

    console_dir = Path(console_dir)
    content = _read_key_file(key_path(console_dir, role))
    if content:
        return content
    if not profiles_path(console_dir).exists():
        return _read_key_file(console_dir / LEGACY_KEY_FILENAME)
    return ""


def key_exists(console_dir: Path, role: str) -> bool:
    return bool(read_key(console_dir, role))


def public_roles(console_dir: Path) -> list[dict[str, Any]]:
    data = load_profiles(console_dir)
    items: list[dict[str, Any]] = []
    for spec in ROLE_SPECS:
        profile = dict(data["roles"][spec["id"]])
        profile.update(
            {
                "id": spec["id"],
                "label": spec["label"],
                "team_id": spec["team_id"],
                "upstream": spec["upstream"],
                "description": spec["description"],
                "has_key": key_exists(console_dir, spec["id"]),
            }
        )
        items.append(profile)
    return items


def _write_key(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def save_role_profiles(console_dir: Path, updates: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Persist role profiles and keys. ``updates`` values come from validate_role_settings."""

    console_dir = Path(console_dir)
    console_dir.mkdir(parents=True, exist_ok=True)
    unknown = [role_id for role_id in updates if role_id not in ROLE_BY_ID]
    if unknown:
        raise ProfileError(f"未知角色：{', '.join(unknown)}")

    # One-time migration from the previous single-profile layout: an existing
    # legacy key keeps applying to every role until the operator changes it.
    if not profiles_path(console_dir).exists():
        legacy_key = _read_key_file(console_dir / LEGACY_KEY_FILENAME)
        if legacy_key:
            for role_id in ROLE_IDS:
                target = key_path(console_dir, role_id)
                if not target.exists():
                    _write_key(target, legacy_key)

    data = load_profiles(console_dir)
    roles: dict[str, dict[str, Any]] = {role_id: dict(profile) for role_id, profile in data["roles"].items()}
    for role_id, update in updates.items():
        roles[role_id] = {
            "provider": update["provider"],
            "base_url": update["base_url"],
            "model": update["model"],
            "timeout_seconds": update["timeout_seconds"],
        }
        target = key_path(console_dir, role_id)
        if update.get("api_key"):
            _write_key(target, update["api_key"])
        elif update.get("clear_key"):
            try:
                target.unlink()
            except FileNotFoundError:
                pass

    document = {
        "version": 2,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "roles": roles,
    }
    path = profiles_path(console_dir)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)
    return {"roles": roles, "updated_at": document["updated_at"]}


def _team_for_vm(vm_name: str) -> str | None:
    if vm_name == "setter":
        return "setter-ai"
    if vm_name == "judge":
        return "judge-ai"
    if vm_name.startswith("solver-"):
        return vm_name
    return None


def _manifest_models(round_dir: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for filename, default_team in (("manifest.setter.json", "setter-ai"), ("manifest.judge.json", "judge-ai")):
        data = _read_json(round_dir / filename, None)
        if not isinstance(data, dict):
            continue
        top_model = data.get("model")
        vms = data.get("vms") if isinstance(data.get("vms"), list) else []
        for vm in vms:
            if not isinstance(vm, dict):
                continue
            vm_name = str(vm.get("name") or "").removeprefix("arena-")
            team = _team_for_vm(vm_name) or default_team
            model = vm.get("model") or top_model
            if isinstance(model, str) and model.strip():
                result[team] = model.strip()
    data = _read_json(round_dir / "manifest.solvers.json", None)
    if isinstance(data, dict):
        top_model = data.get("model")
        vms = data.get("vms") if isinstance(data.get("vms"), list) else []
        for vm in vms:
            if not isinstance(vm, dict):
                continue
            vm_name = str(vm.get("name") or "").removeprefix("arena-")
            team = _team_for_vm(vm_name)
            if team is None:
                continue
            model = vm.get("model") or top_model
            if isinstance(model, str) and model.strip():
                result[team] = model.strip()
    return result


def detect_baked_models(round_dir: Path, gateway_config: dict[str, Any]) -> dict[str, str]:
    """Best-effort map of team id -> model name baked into that role's VM seed."""

    round_dir = Path(round_dir)
    result: dict[str, str] = {}
    seed_dir = round_dir / "seed-src"
    if seed_dir.exists():
        for path in sorted(seed_dir.glob("*.user-data.yaml")):
            stem = path.name[: -len(".user-data.yaml")]
            if not stem.startswith("arena-"):
                continue
            team = _team_for_vm(stem[len("arena-") :])
            if team is None:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            match = _ENV_MODEL_RE.search(text)
            if match:
                value = match.group(1).strip().strip("\"'")
                if value:
                    result[team] = value
    for team, model in _manifest_models(round_dir).items():
        result.setdefault(team, model)
    teams = gateway_config.get("teams") if isinstance(gateway_config.get("teams"), dict) else {}
    for team_id, team in teams.items():
        if team_id in result or not isinstance(team, dict):
            continue
        allowed = team.get("allowed_models")
        if isinstance(allowed, list) and allowed and isinstance(allowed[0], str) and allowed[0].strip():
            result[team_id] = allowed[0].strip()
    return result


def apply_profiles_to_round(
    round_dir: Path,
    console_dir: Path,
    profiles: dict[str, dict[str, Any]],
    backup_dir: Path,
) -> dict[str, Any]:
    """Rewrite one round's gateway config so each present role uses its own AI.

    The original config is backed up first. All generated configs are validated
    with the real gateway config parser before anything is written.
    """

    round_dir = Path(round_dir)
    console_dir = Path(console_dir)
    cfg_path = round_dir / "gateway" / "config.json"
    existing = _read_json(cfg_path, None)
    if not isinstance(existing, dict):
        raise ProfileError(f"回合 {round_dir.name} 没有网关配置")
    updated = copy.deepcopy(existing)
    teams = updated.get("teams")
    if not isinstance(teams, dict):
        raise ProfileError(f"回合 {round_dir.name} 的网关配置缺少 teams")
    existing_upstreams = updated.get("upstreams") if isinstance(updated.get("upstreams"), dict) else {}
    baked_models = detect_baked_models(round_dir, existing)

    role_entries: list[dict[str, Any]] = []
    assigned_teams: set[str] = set()
    for spec in ROLE_SPECS:
        team_id = spec["team_id"]
        team = teams.get(team_id)
        if not isinstance(team, dict):
            continue
        profile = _coerce_stored_profile((profiles or {}).get(spec["id"]))
        target_model = profile["model"]
        baked = baked_models.get(team_id)
        if not baked:
            allowed = team.get("allowed_models")
            if isinstance(allowed, list) and allowed and isinstance(allowed[0], str):
                baked = allowed[0].strip() or None
        baked = baked or target_model
        client_models = [baked]
        if target_model != baked:
            client_models.append(target_model)
        upstream: dict[str, Any] = {
            "base_url": profile["base_url"],
            "api_key_env": None,
            "models": client_models,
            "timeout_seconds": profile["timeout_seconds"],
        }
        if target_model != baked:
            upstream["model_map"] = {baked: target_model}
        if profile["provider"] == "openai_compatible":
            key = read_key(console_dir, spec["id"])
            if key:
                rel = os.path.relpath(key_path(console_dir, spec["id"]), cfg_path.parent)
                upstream["api_key_file"] = Path(rel).as_posix()
        role_entries.append(
            {
                "role": spec["id"],
                "team_id": team_id,
                "upstream": spec["upstream"],
                "upstream_config": upstream,
                "client_models": client_models,
                "target_model": target_model,
            }
        )
        assigned_teams.add(team_id)

    if not role_entries:
        return {
            "changed": False,
            "roles": {},
            "backup": None,
            "message": f"回合 {round_dir.name} 没有可匹配的角色队伍，未修改配置",
        }

    # Keep console-managed upstreams only if an unmanaged team still references
    # them; otherwise drop stale ones from earlier console versions.
    unmanaged_refs: set[str] = set()
    for team_id, team in teams.items():
        if team_id in assigned_teams or not isinstance(team, dict):
            continue
        refs = team.get("allowed_upstreams")
        if isinstance(refs, list):
            unmanaged_refs.update(str(name) for name in refs)
    new_upstreams = {
        name: upstream
        for name, upstream in existing_upstreams.items()
        if not (name.startswith(CONSOLE_UPSTREAM_PREFIX) and name not in unmanaged_refs)
    }
    for entry in role_entries:
        new_upstreams[entry["upstream"]] = entry["upstream_config"]
        team = teams[entry["team_id"]]
        team["allowed_models"] = list(entry["client_models"])
        team["allowed_upstreams"] = [entry["upstream"]]

    updated["upstreams"] = new_upstreams
    default_upstream = existing.get("default_upstream")
    if default_upstream not in new_upstreams:
        default_upstream = next(
            (entry["upstream"] for entry in role_entries if entry["upstream"] in new_upstreams),
            next(iter(new_upstreams), None),
        )
        if default_upstream is None:
            raise ProfileError(f"回合 {round_dir.name} 没有可用的模型上游")
        updated["default_upstream"] = default_upstream

    # Validate with the same parser the gateway uses. Import lazily so the
    # console keeps working if it is launched from another directory.
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from gateway.config import ConfigError, config_from_dict  # noqa: PLC0415

    try:
        config_from_dict(updated, base_dir=cfg_path.parent)
    except ConfigError as exc:
        raise ProfileError(f"生成的网关配置未通过校验：{exc}") from exc

    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_path = backup_dir / f"{round_dir.name}-gateway-{stamp}.json"
    backup_path.write_text(json.dumps(existing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    cfg_path.write_text(json.dumps(updated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    summary: dict[str, Any] = {}
    for entry in role_entries:
        summary[entry["role"]] = {
            "team_id": entry["team_id"],
            "upstream": entry["upstream"],
            "client_models": entry["client_models"],
            "target_model": entry["target_model"],
        }
    return {
        "changed": True,
        "roles": summary,
        "backup": str(backup_path),
        "message": f"已应用到 {round_dir.name}",
    }


def summarize_gateway_config(round_id: str, cfg_path: Path, data: dict[str, Any]) -> dict[str, Any]:
    """Build a safe (no key values, no local paths) gateway summary for the UI."""

    cfg_path = Path(cfg_path)
    upstreams_raw = data.get("upstreams") if isinstance(data.get("upstreams"), dict) else {}
    upstreams: list[dict[str, Any]] = []
    for name, upstream in upstreams_raw.items():
        if not isinstance(upstream, dict):
            continue
        key_configured = False
        if upstream.get("api_key_env"):
            key_configured = bool(os.environ.get(str(upstream["api_key_env"]), "").strip())
        if upstream.get("api_key_file"):
            key_file = Path(str(upstream["api_key_file"]))
            if not key_file.is_absolute():
                key_file = (cfg_path.parent / key_file).resolve()
            key_configured = key_configured or key_file.exists()
        model_map = upstream.get("model_map") if isinstance(upstream.get("model_map"), dict) else {}
        upstreams.append(
            {
                "name": name,
                "base_url": upstream.get("base_url"),
                "models": upstream.get("models"),
                "model_map": model_map,
                "key_configured": key_configured,
            }
        )
    teams = data.get("teams") if isinstance(data.get("teams"), dict) else {}
    role_assignments: dict[str, Any] = {}
    for spec in ROLE_SPECS:
        team = teams.get(spec["team_id"])
        item: dict[str, Any] = {"present": isinstance(team, dict), "team_id": spec["team_id"]}
        if isinstance(team, dict):
            allowed_upstreams = team.get("allowed_upstreams")
            allowed_models = team.get("allowed_models")
            item["allowed_upstreams"] = allowed_upstreams if isinstance(allowed_upstreams, list) else []
            item["allowed_models"] = allowed_models if isinstance(allowed_models, list) else []
            upstream_name = next(
                (name for name in item["allowed_upstreams"] if name in upstreams_raw),
                None,
            )
            item["upstream"] = upstream_name
            item["managed"] = spec["upstream"] in item["allowed_upstreams"]
            upstream_obj = upstreams_raw.get(upstream_name) if upstream_name else None
            if isinstance(upstream_obj, dict):
                mapping = upstream_obj.get("model_map") if isinstance(upstream_obj.get("model_map"), dict) else {}
                if mapping:
                    item["target_models"] = sorted({str(value) for value in mapping.values()})
                elif isinstance(upstream_obj.get("models"), list):
                    item["target_models"] = list(upstream_obj["models"])
                else:
                    item["target_models"] = list(item["allowed_models"])
        role_assignments[spec["id"]] = item
    return {
        "round_id": round_id,
        "default_upstream": data.get("default_upstream"),
        "upstreams": upstreams,
        "roles": role_assignments,
    }
