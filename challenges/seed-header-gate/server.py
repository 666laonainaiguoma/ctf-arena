#!/usr/bin/env python3
"""Synthetic "Header Gate" CTF seed target.

This service is intentionally vulnerable: it trusts a spoofable forwarding
header. Run it only inside an isolated lab VM. It is not a template for real
authentication or production deployments.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8000
TRUSTED_HEADER = "X-Arena-Forwarded-For"
TRUSTED_VALUE = "127.0.0.1"
FLAG_PATTERN = re.compile(r"FLAG\{[0-9a-f]{32}\}")

LANDING_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="arena-edge" content="trusts X-Arena-Forwarded-For">
  <title>Header Gate</title>
</head>
<body>
  <h1>Header Gate</h1>
  <p>The flag lives at <code>/flag</code>. Only requests arriving through the
  local arena edge are allowed to read it.</p>
  <p>Deployment notes: see <a href="/robots.txt">robots.txt</a>.</p>
  <!-- arena-edge: local requests are identified by X-Arena-Forwarded-For: 127.0.0.1 -->
</body>
</html>
"""

ROBOTS_TXT = """User-agent: *
Disallow: /flag

# arena-edge note: trusted local requests carry
# X-Arena-Forwarded-For: 127.0.0.1
"""


class ConfigurationError(ValueError):
    """Raised when the seed target is not given a usable lab flag."""


def load_flag(raw: object) -> str:
    """Validate ARENA_FLAG and return the canonical value or raise.

    Error messages never include the supplied value so a malformed secret does
    not end up in logs.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ConfigurationError("ARENA_FLAG is required and must not be empty")
    candidate = raw.strip()
    if FLAG_PATTERN.fullmatch(candidate) is None:
        raise ConfigurationError("ARENA_FLAG must have the form FLAG{<32 lowercase hex>}")
    return candidate


class ArenaSeedHandler(BaseHTTPRequestHandler):
    """HTTP handler for the intentionally small seed challenge."""

    server_version = "ArenaSeed/1.0"
    sys_version = ""

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        # Request lines can contain attacker-controlled queries. Keep quiet so a
        # stray flag in a URL never ends up in a service log.
        return

    def _send(
        self,
        status: int,
        body: str | bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for name, value in extra_headers.items():
                self.send_header(name, value)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, status: int, payload: dict[str, object], extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload, sort_keys=True)
        self._send(status, body, "application/json; charset=utf-8", extra_headers)

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path

        if path == "/":
            self._send(
                200,
                LANDING_HTML,
                "text/html; charset=utf-8",
                {"X-Arena-Edge": "trust-proxy"},
            )
            return

        if path == "/robots.txt":
            self._send(200, ROBOTS_TXT, "text/plain; charset=utf-8")
            return

        if path == "/flag":
            supplied = self.headers.get(TRUSTED_HEADER, "").strip()
            if supplied == TRUSTED_VALUE:
                # Only the trusted edge response carries the secret.
                self._send(200, self.server.flag, "text/plain; charset=utf-8")  # type: ignore[attr-defined]
            else:
                self._send_json(
                    403,
                    {
                        "error": "forbidden",
                        "message": "trusted edge requests only",
                    },
                )
            return

        self._send_json(404, {"error": "not_found"})

    def _method_not_allowed(self) -> None:
        self._send_json(
            405,
            {"error": "method_not_allowed", "allowed": ["GET"]},
            {"Allow": "GET"},
        )

    do_POST = _method_not_allowed
    do_PUT = _method_not_allowed
    do_PATCH = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_OPTIONS = _method_not_allowed
    do_TRACE = _method_not_allowed
    do_CONNECT = _method_not_allowed


class ArenaSeedServer(ThreadingHTTPServer):
    """Threading HTTP server carrying one validated flag for its lifetime."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], flag: object) -> None:
        # Validate before binding the socket so a misconfigured target fails
        # closed and never starts listening.
        self.flag = load_flag(flag)
        super().__init__(server_address, ArenaSeedHandler)


def create_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, flag: object = None) -> ArenaSeedServer:
    """Create a server bound to host:port; port 0 asks the OS for an ephemeral port."""
    return ArenaSeedServer((host, port), flag)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Synthetic Header Gate seed target for the isolated CTF Arena lab."
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("ARENA_BIND_HOST", DEFAULT_HOST),
        help="Bind address (default: %(default)s)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("ARENA_PORT", str(DEFAULT_PORT))),
        help="Listen port (default: %(default)s)",
    )
    args = parser.parse_args(argv)

    try:
        server = create_server(args.host, args.port, os.environ.get("ARENA_FLAG"))
    except ConfigurationError as exc:
        print(f"arena-seed: configuration error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"arena-seed: cannot listen on {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 3

    print(f"arena-seed: listening on http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
