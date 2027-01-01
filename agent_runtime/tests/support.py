from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable


class LocalHTTPServer:
    """Tiny localhost JSON server for offline HTTP tests."""

    def __init__(self, responder: Callable[[dict[str, Any]], tuple[int, Any]]):
        owner = self
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length)
                try:
                    body: Any = json.loads(raw.decode("utf-8")) if raw else None
                except Exception:
                    body = raw.decode("utf-8", errors="replace")
                request = {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body,
                    "raw": raw,
                }
                with owner._lock:
                    owner.requests.append(request)
                try:
                    status, payload = responder(request)
                except Exception:
                    status, payload = 500, {"error": "test responder failed"}
                try:
                    if isinstance(payload, str):
                        data = payload.encode("utf-8")
                    else:
                        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except Exception:
                    pass

            def log_message(self, fmt: str, *args: Any) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://{host}:{port}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2.0)

    def __enter__(self) -> "LocalHTTPServer":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()
