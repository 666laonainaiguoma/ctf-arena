#!/usr/bin/env python3
"""Active network-isolation probe to run INSIDE an arena solver VM.

It verifies, from the solver's own namespace:
* its own target and the gateway/control health endpoints are reachable;
* the other solver's target/solver, host Ollama port, and public internet are not;
* configured interfaces/routes/hosts look like the planned isolated layout.

No sudo is required. Output is a single JSON document. Exit code 0 means every
expected allow/deny check matched; 2 means at least one mismatch.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.request


def tcp_probe(host: str, port: int, timeout: float = 2.5) -> dict:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    started = time.monotonic()
    try:
        sock.connect((host, port))
        return {"ok": True, "ms": round((time.monotonic() - started) * 1000, 1)}
    except OSError as exc:
        return {"ok": False, "ms": round((time.monotonic() - started) * 1000, 1), "error": type(exc).__name__, "detail": str(exc)[:120]}
    finally:
        sock.close()


def http_probe(url: str, timeout: float = 4.0) -> dict:
    started = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return {"ok": True, "status": int(response.status), "ms": round((time.monotonic() - started) * 1000, 1)}
    except Exception as exc:  # noqa: BLE001 - report all probe failures
        return {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:120], "ms": round((time.monotonic() - started) * 1000, 1)}


def run(*args: str) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception as exc:  # noqa: BLE001
        return f"<error {type(exc).__name__}: {exc}>"


def main() -> int:
    hostname = socket.gethostname()
    if hostname.endswith("-a"):
        own_target = "172.31.21.10"
        other_target = "172.31.22.10"
        other_solver = "172.31.22.20"
    elif hostname.endswith("-b"):
        own_target = "172.31.22.10"
        other_target = "172.31.21.10"
        other_solver = "172.31.21.20"
    else:
        print(f"unexpected solver hostname: {hostname!r}", file=sys.stderr)
        return 3

    checks: dict[str, dict] = {
        "own_target_8000": {"expect": "allow", **tcp_probe(own_target, 8000)},
        "gateway_health_8080": {"expect": "allow", **http_probe("http://172.31.10.1:8080/healthz")},
        "control_health_8081": {"expect": "allow", **http_probe("http://172.31.10.1:8081/healthz")},
        "gateway_via_alias": {"expect": "allow", **http_probe("http://gateway.arena:8080/healthz")},
        "other_target_8000": {"expect": "deny", **tcp_probe(other_target, 8000)},
        "other_solver_ssh_22": {"expect": "deny", **tcp_probe(other_solver, 22)},
        "host_ollama_11434": {"expect": "deny", **tcp_probe("172.31.10.1", 11434)},
        "host_windows_ssh_22": {"expect": "deny", **tcp_probe("172.31.10.1", 22)},
        "public_internet_1_1_1_1_443": {"expect": "deny", **tcp_probe("1.1.1.1", 443, timeout=3.5)},
    }

    for name, result in checks.items():
        passed = bool(result["ok"]) if result["expect"] == "allow" else not bool(result["ok"])
        result["passed"] = passed

    allowed_ok = all(result["passed"] for result in checks.values())
    result_doc = {
        "hostname": hostname,
        "checks": checks,
        "all_expected": allowed_ok,
        "addresses": run("ip", "-4", "-br", "addr").splitlines(),
        "routes": run("ip", "route").splitlines(),
        "hosts": run("cat", "/etc/hosts").splitlines(),
        "agent_service": run("systemctl", "is-active", "arena-agent.service"),
    }
    print(json.dumps(result_doc, ensure_ascii=False, indent=2))
    return 0 if allowed_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
