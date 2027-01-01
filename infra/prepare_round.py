#!/usr/bin/env python3
"""Prepare all offline artifacts for one isolated seed-challenge round.

Run with the infra virtualenv from ctf-arena:

    .venv\\Scripts\\python.exe infra\\prepare_round.py --round-id round1 \\
        --out artifacts\\rounds\\round1

What it does (no Hyper-V, no network, no model calls):
* creates a control-plane SQLite round (status=created) and per-solver flags;
* generates per-team gateway config (hashed tokens) and local secrets;
* renders cloud-init user-data/network-config and seed ISOs for router,
  isolated solver VMs, and their target VMs;
* writes a provisioning manifest consumed after Hyper-V is enabled.

The round is intentionally NOT started here. Start it only after the host
services and VMs are ready. Treat everything under the round directory as
sensitive (it contains live tokens/flags and seed ISOs).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
INFRA = Path(__file__).resolve().parent
for path in (str(ROOT), str(INFRA)):
    if path not in sys.path:
        sys.path.insert(0, path)

from cloudinit import (  # noqa: E402
    render_meta_data,
    render_network_config,
    render_router_user_data,
    render_solver_user_data,
    render_target_user_data,
    solver_task_prompt,
)
from control.ctfarena_control.store import Store  # noqa: E402
from lab_plan import (  # noqa: E402
    CONTROL_PORT,
    GATEWAY_PORT,
    HOST_SERVICES_IP,
    ROUTER,
    SOLVER_IDS,
    SOLVERS,
    TARGETS,
    VmPlan,
)
from seed_iso import build_seed_iso  # noqa: E402


ROUND_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _rel(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _vm_manifest(vm: VmPlan, seed_iso: Path, round_dir: Path) -> dict[str, Any]:
    return {
        "name": vm.name,
        "hostname": vm.hostname,
        "role": vm.role,
        "cpus": vm.cpus,
        "memory_mb": vm.memory_mb,
        "interfaces": [
            {
                "name": iface.name,
                "switch": iface.switch,
                "mac": iface.mac,
                "mac_hyperv": iface.mac.replace(":", "").upper(),
                "address": iface.address,
                "gateway": iface.gateway,
            }
            for iface in vm.interfaces
        ],
        "seed_iso": _rel(seed_iso, round_dir),
        "disk": f"vms/{vm.name}.vhdx",
    }


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def prepare_round(args: argparse.Namespace) -> dict[str, Any]:
    round_id = args.round_id.strip()
    if not ROUND_ID_RE.fullmatch(round_id):
        raise ValueError("round-id must match [a-z0-9][a-z0-9_-]{1,47}")
    solver_ids = [part.strip() for part in args.solvers.split(",") if part.strip()]
    if not solver_ids or any(s not in SOLVER_IDS for s in solver_ids):
        raise ValueError(f"solvers must be a comma-separated subset of {SOLVER_IDS}")
    if len(set(solver_ids)) != len(solver_ids):
        raise ValueError("solvers must be unique")
    if args.max_steps < 1 or args.max_wall_seconds < 30 or args.max_total_tokens < 1000:
        raise ValueError("budgets are too small")

    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"output directory must be absent or empty: {out}")
    out.mkdir(parents=True, exist_ok=True)
    for sub in ("control", "gateway", "seeds", "seed-src", "secrets", "vms"):
        (out / sub).mkdir(parents=True, exist_ok=True)

    ssh_key: str | None = None
    ssh_path = Path(args.ssh_pubkey_file) if args.ssh_pubkey_file else None
    if ssh_path and not ssh_path.is_absolute():
        ssh_path = ROOT / ssh_path
    if ssh_path and ssh_path.exists():
        ssh_key = ssh_path.read_text(encoding="utf-8").strip()
    elif ssh_path:
        raise ValueError(f"SSH public key not found: {ssh_path}")
    else:
        print("[warn] no SSH public key supplied; operator SSH access is disabled", file=sys.stderr)

    challenge_id = args.challenge_id
    db_path = out / "control" / "arena.sqlite3"
    control_tokens: dict[str, str] = {}
    flags: dict[str, str] = {}
    with Store(db_path) as store:
        store.create_round(
            round_id,
            "CTF Arena isolated seed round",
            mode="challenge_authoring",
            setter_metadata={
                "challenge_source": "curated seed-header-gate (not AI-set)",
                "isolation": "Hyper-V VMs + private per-solver switches + router VM",
                "model": args.model,
                "prepared_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        for solver_id in solver_ids:
            _team, token = store.add_team(
                round_id,
                solver_id,
                name=f"Solver {solver_id.removeprefix('solver-').upper()}",
                role="solver",
                max_wall_seconds=args.max_wall_seconds,
                max_tokens=args.max_total_tokens,
                max_steps=args.max_steps,
            )
            control_tokens[solver_id] = token
        store.add_team(
            round_id,
            "judge-ai",
            name="Judge AI",
            role="judge",
            max_wall_seconds=300,
            max_tokens=40000,
            max_steps=3,
        )
        store.add_challenge(
            round_id,
            challenge_id,
            title="Header Gate",
            category="web",
            points=100,
            description="Synthetic easy web target used to validate the isolated lab.",
        )
        for solver_id in solver_ids:
            flags[solver_id] = store.issue_flag(round_id, solver_id, challenge_id)

    # Gateway config: one independent gateway token per role/team.
    solver_gateway_tokens = {sid: secrets.token_urlsafe(32) for sid in solver_ids}
    judge_gateway_token = secrets.token_urlsafe(32)
    teams_cfg: dict[str, Any] = {}
    for solver_id in solver_ids:
        teams_cfg[solver_id] = {
            "token_sha256": _token_hash(solver_gateway_tokens[solver_id]),
            "allowed_models": [args.model],
            "allowed_upstreams": ["ollama"],
            "budgets": {
                "max_requests": args.max_steps + 3,
                "max_total_tokens": args.max_total_tokens,
                "max_wall_seconds": args.max_wall_seconds,
            },
        }
    teams_cfg["judge-ai"] = {
        "token_sha256": _token_hash(judge_gateway_token),
        "allowed_models": [args.model],
        "allowed_upstreams": ["ollama"],
        "budgets": {"max_requests": 4, "max_total_tokens": 40000, "max_wall_seconds": 300},
    }
    gateway_config = {
        "upstreams": {
            "ollama": {
                "base_url": args.upstream_base_url,
                "api_key_env": None,
                "models": [args.model],
                "timeout_seconds": args.http_timeout,
            }
        },
        "default_upstream": "ollama",
        "teams": teams_cfg,
        "limits": {"max_request_bytes": 1048576, "max_response_bytes": 8388608},
        "audit": {
            "path": "audit.jsonl",
            "log_prompts": True,
            "max_payload_chars": 1000000,
        },
        "budgets_db": "budgets.sqlite3",
        "server": {"host": HOST_SERVICES_IP, "port": GATEWAY_PORT},
    }
    gateway_config_path = out / "gateway" / "config.json"
    _write_text(gateway_config_path, json.dumps(gateway_config, indent=2) + "\n")

    gateway_url = f"http://{HOST_SERVICES_IP}:{GATEWAY_PORT}/v1"
    submit_url = f"http://{HOST_SERVICES_IP}:{CONTROL_PORT}/api/v1/submissions"
    task_prompt = solver_task_prompt()
    prompt_path = out / "task_prompt.txt"
    _write_text(prompt_path, task_prompt)

    seed_entries: list[tuple[VmPlan, Path]] = []

    # Router seed.
    router_meta = render_meta_data(f"{round_id}-router", ROUTER.hostname)
    router_network = render_network_config(ROUTER.interfaces)
    router_user = render_router_user_data(ROUTER, ssh_pubkey=ssh_key)
    _write_text(out / "seed-src" / "arena-router.user-data.yaml", router_user)
    _write_text(out / "seed-src" / "arena-router.network-config.yaml", router_network)
    _write_text(out / "seed-src" / "arena-router.meta-data.yaml", router_meta)
    router_iso = build_seed_iso(
        out / "seeds" / "arena-router.iso",
        user_data=router_user,
        meta_data=router_meta,
        network_config=router_network,
    )
    seed_entries.append((ROUTER, router_iso))

    solver_manifest: list[dict[str, Any]] = []
    for solver_id in solver_ids:
        vm = SOLVERS[solver_id]
        target_vm = TARGETS[solver_id]
        target_ip = target_vm.interfaces[0].ip_interface.ip
        solver_meta = render_meta_data(f"{round_id}-{solver_id}", vm.hostname)
        solver_network = render_network_config(vm.interfaces)
        solver_user = render_solver_user_data(
            vm,
            gateway_url=gateway_url,
            gateway_token=solver_gateway_tokens[solver_id],
            model=args.model,
            submit_url=submit_url,
            team_token=control_tokens[solver_id],
            round_id=round_id,
            challenge_id=challenge_id,
            task_prompt=task_prompt,
            max_steps=args.max_steps,
            max_wall_seconds=args.max_wall_seconds,
            max_total_tokens=args.max_total_tokens,
            command_timeout=args.command_timeout,
            http_timeout=args.http_timeout,
            ssh_pubkey=ssh_key,
        )
        _write_text(out / "seed-src" / f"{vm.name}.user-data.yaml", solver_user)
        _write_text(out / "seed-src" / f"{vm.name}.network-config.yaml", solver_network)
        _write_text(out / "seed-src" / f"{vm.name}.meta-data.yaml", solver_meta)
        solver_iso = build_seed_iso(
            out / "seeds" / f"{vm.name}.iso",
            user_data=solver_user,
            meta_data=solver_meta,
            network_config=solver_network,
        )
        seed_entries.append((vm, solver_iso))

        target_meta = render_meta_data(f"{round_id}-{solver_id}-target", target_vm.hostname)
        target_network = render_network_config(target_vm.interfaces)
        target_user = render_target_user_data(target_vm, flag=flags[solver_id], ssh_pubkey=ssh_key)
        _write_text(out / "seed-src" / f"{target_vm.name}.user-data.yaml", target_user)
        _write_text(out / "seed-src" / f"{target_vm.name}.network-config.yaml", target_network)
        _write_text(out / "seed-src" / f"{target_vm.name}.meta-data.yaml", target_meta)
        target_iso = build_seed_iso(
            out / "seeds" / f"{target_vm.name}.iso",
            user_data=target_user,
            meta_data=target_meta,
            network_config=target_network,
        )
        seed_entries.append((target_vm, target_iso))

        solver_manifest.append(
            {
                "id": solver_id,
                "solver_vm": vm.name,
                "target_vm": target_vm.name,
                "target_ip": str(target_ip),
                "target_port": 8000,
                "challenge_id": challenge_id,
                "points": 100,
            }
        )

    # Persist secrets only in the gitignored round secrets directory.
    round_secrets = {
        "round_id": round_id,
        "note": "SENSITIVE LIVE SECRETS. Never commit or share.",
        "solvers": {
            sid: {
                "control_token": control_tokens[sid],
                "gateway_token": solver_gateway_tokens[sid],
                "flag": flags[sid],
            }
            for sid in solver_ids
        },
        "judge": {"gateway_token": judge_gateway_token},
    }
    _write_text(out / "secrets" / "round_secrets.json", json.dumps(round_secrets, indent=2) + "\n")

    manifest: dict[str, Any] = {
        "round_id": round_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": args.model,
        "challenge_id": challenge_id,
        "round_status": "created",
        "host": {
            "services_ip": HOST_SERVICES_IP,
            "gateway_port": GATEWAY_PORT,
            "control_port": CONTROL_PORT,
            "model_upstream": args.upstream_base_url,
        },
        "paths": {
            "round_dir": str(out.resolve()),
            "control_db": "control/arena.sqlite3",
            "gateway_config": "gateway/config.json",
            "gateway_audit": "gateway/audit.jsonl",
            "gateway_budgets_db": "gateway/budgets.sqlite3",
            "secrets": "secrets/round_secrets.json",
            "base_vhdx_expected": "artifacts/images/ubuntu-24.04-arena-base.vhdx",
        },
        "vms": [_vm_manifest(vm, iso, out) for vm, iso in seed_entries],
        "solvers": solver_manifest,
        "next_steps": [
            "Convert the Ubuntu cloud image to VHDX and copy it per VM after WSL is ready.",
            "Create Hyper-V VMs from this manifest and attach the seed ISOs.",
            "Start Ollama (set OLLAMA_MODELS to your local model store if needed) and bind gateway/control to the host services IP.",
            "Run: python -m control --db <control_db> start-round --round-id <round_id>.",
            "Start router/target VMs, then solver VMs; monitor gateway audit and control submissions.",
        ],
    }
    manifest_path = out / "manifest.json"
    _write_text(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    return {
        "round_id": round_id,
        "round_dir": str(out.resolve()),
        "manifest": str(manifest_path.resolve()),
        "vm_count": len(manifest["vms"]),
        "solver_ids": solver_ids,
        "round_status": "created",
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--round-id", default="round1")
    parser.add_argument("--out", default=None, help="round directory (default: artifacts/rounds/<round-id>)")
    parser.add_argument("--solvers", default="solver-a,solver-b", help="comma-separated solver IDs from solver-a/b/c")
    parser.add_argument("--challenge-id", default="seed-header-gate")
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--upstream-base-url", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--ssh-pubkey-file", default="artifacts/secrets/arena_ops_ed25519.pub")
    parser.add_argument("--max-steps", type=int, default=12)
    parser.add_argument("--max-wall-seconds", type=int, default=420)
    parser.add_argument("--max-total-tokens", type=int, default=120000)
    parser.add_argument("--command-timeout", type=int, default=30)
    parser.add_argument("--http-timeout", type=int, default=300)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.out is None:
        args.out = f"artifacts/rounds/{args.round_id}"
    try:
        summary = prepare_round(args)
    except Exception as exc:
        print(f"[error] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
