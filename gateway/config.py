"""Configuration loading and validation for the CTF Arena LLM gateway."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


class ConfigError(ValueError):
    """Raised when a gateway configuration file is invalid."""


@dataclass(frozen=True)
class UpstreamConfig:
    name: str
    base_url: str
    api_key_env: str | None
    models: tuple[str, ...] | None
    timeout_seconds: float
    api_key_file: Path | None = None
    model_map: tuple[tuple[str, str], ...] = ()

    def chat_completions_url(self) -> str:
        return self.base_url.rstrip("/") + "/chat/completions"

    def resolve_model(self, model: str) -> str:
        """Translate a client-visible model name to the model sent upstream."""

        for source, target in self.model_map:
            if source == model:
                return target
        return model


@dataclass(frozen=True)
class BudgetLimits:
    max_requests: int
    max_total_tokens: int
    max_wall_seconds: float


@dataclass(frozen=True)
class TeamConfig:
    id: str
    token_sha256: str
    allowed_models: tuple[str, ...] | None
    allowed_upstreams: tuple[str, ...] | None
    budgets: BudgetLimits


@dataclass(frozen=True)
class LimitsConfig:
    max_request_bytes: int
    max_response_bytes: int


@dataclass(frozen=True)
class AuditConfig:
    path: Path
    log_prompts: bool
    max_payload_chars: int


@dataclass(frozen=True)
class ServerConfig:
    host: str
    port: int


@dataclass(frozen=True)
class GatewayConfig:
    upstreams: dict[str, UpstreamConfig]
    default_upstream: str
    teams: dict[str, TeamConfig]
    limits: LimitsConfig
    audit: AuditConfig
    budgets_db: Path
    server: ServerConfig


def _require_mapping(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be an object")
    return value


def _require_non_empty_str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} must be a non-empty string")
    return value.strip()


def _positive_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"{where} must be a positive integer")
    return value


def _positive_number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"{where} must be a positive number")
    return float(value)


def _string_list(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{where} must be a non-empty list of strings")
    result: list[str] = []
    for index, item in enumerate(value):
        result.append(_require_non_empty_str(item, f"{where}[{index}]"))
    return tuple(result)


def _resolve_path(value: Any, where: str, base_dir: Path) -> Path:
    raw = _require_non_empty_str(value, where)
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def _parse_budget(value: Any, where: str) -> BudgetLimits:
    obj = _require_mapping(value, where)
    for key in ("max_requests", "max_total_tokens", "max_wall_seconds"):
        if key not in obj:
            raise ConfigError(f"{where}.{key} is required")
    return BudgetLimits(
        max_requests=_positive_int(obj["max_requests"], f"{where}.max_requests"),
        max_total_tokens=_positive_int(obj["max_total_tokens"], f"{where}.max_total_tokens"),
        max_wall_seconds=_positive_number(obj["max_wall_seconds"], f"{where}.max_wall_seconds"),
    )


def _parse_upstream(name: str, value: Any, base_dir: Path) -> UpstreamConfig:
    where = f"upstreams.{name}"
    obj = _require_mapping(value, where)
    base_url = _require_non_empty_str(obj.get("base_url"), f"{where}.base_url")
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ConfigError(f"{where}.base_url must be an http:// or https:// URL")

    api_key_env_raw = obj.get("api_key_env")
    if api_key_env_raw is None:
        api_key_env = None
    else:
        api_key_env = _require_non_empty_str(api_key_env_raw, f"{where}.api_key_env")

    api_key_file_raw = obj.get("api_key_file")
    api_key_file = None
    if api_key_file_raw is not None:
        api_key_file = _resolve_path(api_key_file_raw, f"{where}.api_key_file", base_dir)
    if api_key_env is not None and api_key_file is not None:
        raise ConfigError(f"{where} cannot set both api_key_env and api_key_file")

    models_raw = obj.get("models")
    if models_raw is None:
        models = None
    else:
        models = _string_list(models_raw, f"{where}.models")

    model_map_raw = obj.get("model_map")
    model_map: tuple[tuple[str, str], ...] = ()
    if model_map_raw is not None:
        mapping = _require_mapping(model_map_raw, f"{where}.model_map")
        pairs: list[tuple[str, str]] = []
        for source, target in mapping.items():
            source_name = _require_non_empty_str(source, f"{where}.model_map key")
            target_name = _require_non_empty_str(target, f"{where}.model_map.{source_name}")
            if models is not None and source_name not in models:
                raise ConfigError(
                    f"{where}.model_map.{source_name} must also be listed in {where}.models"
                )
            pairs.append((source_name, target_name))
        model_map = tuple(pairs)

    timeout_seconds = _positive_number(obj.get("timeout_seconds", 120), f"{where}.timeout_seconds")
    return UpstreamConfig(
        name=name,
        base_url=base_url.rstrip("/"),
        api_key_env=api_key_env,
        models=models,
        timeout_seconds=timeout_seconds,
        api_key_file=api_key_file,
        model_map=model_map,
    )


def _parse_team(
    team_id: str,
    value: Any,
    upstream_names: set[str],
    default_budgets: BudgetLimits | None,
) -> TeamConfig:
    where = f"teams.{team_id}"
    obj = _require_mapping(value, where)
    token_hash = obj.get("token_sha256")
    if not isinstance(token_hash, str) or len(token_hash) != 64 or any(
        ch not in "0123456789abcdefABCDEF" for ch in token_hash
    ):
        raise ConfigError(f"{where}.token_sha256 must be a 64-character hex SHA-256 digest")

    allowed_models_raw = obj.get("allowed_models")
    allowed_models = (
        None if allowed_models_raw is None else _string_list(allowed_models_raw, f"{where}.allowed_models")
    )

    allowed_upstreams_raw = obj.get("allowed_upstreams")
    if allowed_upstreams_raw is None:
        allowed_upstreams = None
    else:
        allowed_upstreams = _string_list(allowed_upstreams_raw, f"{where}.allowed_upstreams")
        unknown = [name for name in allowed_upstreams if name not in upstream_names]
        if unknown:
            raise ConfigError(f"{where}.allowed_upstreams references unknown upstream(s): {', '.join(unknown)}")

    budgets_raw = obj.get("budgets", default_budgets)
    if budgets_raw is None:
        raise ConfigError(f"{where}.budgets is required (or configure top-level default_budgets)")
    budgets = _parse_budget(budgets_raw, f"{where}.budgets")
    return TeamConfig(
        id=team_id,
        token_sha256=token_hash.lower(),
        allowed_models=allowed_models,
        allowed_upstreams=allowed_upstreams,
        budgets=budgets,
    )


def config_from_dict(data: Any, *, base_dir: Path | str | None = None) -> GatewayConfig:
    """Validate a decoded config mapping and return a GatewayConfig."""

    root = _require_mapping(data, "config")
    base = Path(base_dir).expanduser().resolve() if base_dir is not None else Path.cwd().resolve()

    upstreams_raw = _require_mapping(root.get("upstreams"), "upstreams")
    if not upstreams_raw:
        raise ConfigError("upstreams must contain at least one upstream")
    upstreams: dict[str, UpstreamConfig] = {}
    for name, value in upstreams_raw.items():
        upstream_name = _require_non_empty_str(name, "upstream name")
        upstreams[upstream_name] = _parse_upstream(upstream_name, value, base)

    default_upstream = _require_non_empty_str(root.get("default_upstream"), "default_upstream")
    if default_upstream not in upstreams:
        raise ConfigError(f"default_upstream '{default_upstream}' is not defined in upstreams")

    default_budgets = None
    if "default_budgets" in root and root["default_budgets"] is not None:
        default_budgets = _parse_budget(root["default_budgets"], "default_budgets")

    teams_raw = _require_mapping(root.get("teams"), "teams")
    if not teams_raw:
        raise ConfigError("teams must contain at least one team")
    teams: dict[str, TeamConfig] = {}
    seen_hashes: dict[str, str] = {}
    for team_id, value in teams_raw.items():
        team_key = _require_non_empty_str(team_id, "team name")
        team = _parse_team(team_key, value, set(upstreams), default_budgets)
        if team.token_sha256 in seen_hashes:
            raise ConfigError(
                f"teams.{team_key}.token_sha256 duplicates teams.{seen_hashes[team.token_sha256]}.token_sha256"
            )
        seen_hashes[team.token_sha256] = team_key
        teams[team_key] = team

    limits_raw = root.get("limits", {})
    limits_obj = _require_mapping(limits_raw, "limits")
    limits = LimitsConfig(
        max_request_bytes=_positive_int(limits_obj.get("max_request_bytes", 1_048_576), "limits.max_request_bytes"),
        max_response_bytes=_positive_int(
            limits_obj.get("max_response_bytes", 8_388_608), "limits.max_response_bytes"
        ),
    )

    audit_obj = _require_mapping(root.get("audit", {}), "audit")
    audit_path = audit_obj.get("path", "artifacts/gateway/audit.jsonl")
    log_prompts = audit_obj.get("log_prompts", False)
    if not isinstance(log_prompts, bool):
        raise ConfigError("audit.log_prompts must be a boolean")
    audit = AuditConfig(
        path=_resolve_path(audit_path, "audit.path", base),
        log_prompts=log_prompts,
        max_payload_chars=_positive_int(
            audit_obj.get("max_payload_chars", 1_000_000), "audit.max_payload_chars"
        ),
    )

    budgets_db = _resolve_path(
        root.get("budgets_db", "artifacts/gateway/budgets.sqlite3"), "budgets_db", base
    )

    server_obj = _require_mapping(root.get("server", {}), "server")
    host = server_obj.get("host", "127.0.0.1")
    if not isinstance(host, str) or not host.strip():
        raise ConfigError("server.host must be a non-empty string")
    port = server_obj.get("port", 8080)
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        raise ConfigError("server.port must be an integer between 1 and 65535")

    return GatewayConfig(
        upstreams=upstreams,
        default_upstream=default_upstream,
        teams=teams,
        limits=limits,
        audit=audit,
        budgets_db=budgets_db,
        server=ServerConfig(host=host.strip(), port=port),
    )


def load_config(path: Path | str) -> GatewayConfig:
    """Load a JSON or YAML gateway config; relative paths resolve against its directory."""

    config_path = Path(path).expanduser().resolve()
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read config {config_path}: {exc}") from exc

    try:
        if config_path.suffix.lower() in (".yaml", ".yml"):
            import yaml  # type: ignore

            data = yaml.safe_load(text)
        else:
            data = json.loads(text)
    except Exception as exc:
        raise ConfigError(f"cannot parse config {config_path}: {exc}") from exc

    return config_from_dict(data, base_dir=config_path.parent)
