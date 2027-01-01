"""Run the CTF Arena LLM gateway with uvicorn."""

from __future__ import annotations

import argparse
import json

import uvicorn

from .app import create_app
from .config import ConfigError, load_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m gateway",
        description="Run the CTF Arena LLM egress gateway.",
    )
    parser.add_argument("--config", default="gateway/config.json", help="path to gateway JSON/YAML config")
    parser.add_argument("--host", default=None, help="override server.host")
    parser.add_argument("--port", type=int, default=None, help="override server.port")
    parser.add_argument("--log-level", default="info", help="uvicorn log level")
    parser.add_argument("--check-config", action="store_true", help="validate config and exit")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        parser.error(str(exc))
        return 2

    if args.check_config:
        summary = {
            "default_upstream": config.default_upstream,
            "upstreams": list(config.upstreams),
            "teams": list(config.teams),
            "server": {"host": config.server.host, "port": config.server.port},
            "audit_path": str(config.audit.path),
            "budgets_db": str(config.budgets_db),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    app = create_app(config)
    uvicorn.run(
        app,
        host=args.host or config.server.host,
        port=args.port or config.server.port,
        log_level=args.log_level,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

