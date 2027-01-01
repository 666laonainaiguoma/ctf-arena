"""Run the CTF Arena console: python -m arena_console [--host HOST] [--port PORT]."""

from __future__ import annotations

import argparse

import uvicorn

from .app import app


def main() -> int:
    parser = argparse.ArgumentParser(description="CTF Arena local console")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1, local only)")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
