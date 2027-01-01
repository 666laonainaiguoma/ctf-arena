from __future__ import annotations

import hashlib
import json
import os
import queue
import sys
import tempfile
import threading
import unittest
import warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

warnings.filterwarnings("ignore", message="Using .*starlette.testclient.*deprecated.*")
from fastapi.testclient import TestClient  # noqa: E402

from gateway.app import create_app, extract_usage  # noqa: E402
from gateway.auth import generate_token, hash_token  # noqa: E402
from gateway.config import ConfigError, load_config  # noqa: E402


TOKEN_A = "ctfg_test_token_solver_a"
TOKEN_B = "ctfg_test_token_solver_b"

SUCCESS_RESPONSE = {
    "id": "chatcmpl-test-1",
    "object": "chat.completion",
    "model": "qwen3:8b",
    "choices": [
        {
            "index": 0,
            "message": {
                "role": "assistant",
                "content": "checking the target",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "bash",
                            "arguments": "{\"command\": \"id\"}",
                        },
                    }
                ],
            },
            "finish_reason": "tool_calls",
        }
    ],
    "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
}


class FakeUpstream:
    """Tiny local OpenAI-compatible HTTP server used instead of a real model."""

    def __init__(self) -> None:
        self.responses: queue.Queue[tuple[int, dict]] = queue.Queue()
        self.requests: list[dict] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    body = None
                owner.requests.append(
                    {
                        "path": self.path,
                        "headers": {key.lower(): value for key, value in self.headers.items()},
                        "json": body,
                    }
                )
                try:
                    status, response = owner.responses.get_nowait()
                except queue.Empty:
                    status, response = 500, {"error": "no response queued"}
                encoded = json.dumps(response).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, fmt: str, *args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def port(self) -> int:
        return int(self.server.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def queue_response(self, status: int, response: dict) -> None:
        self.responses.put((status, response))

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class GatewayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.upstream = FakeUpstream()
        self.addCleanup(self.upstream.close)
        self.now = [1000.0]
        self.client_cm: TestClient | None = None

    def make_config(self, **overrides: object) -> dict:
        config: dict = {
            "upstreams": {
                "fake": {
                    "base_url": self.upstream.base_url,
                    "api_key_env": None,
                    "models": ["qwen3:8b", "other-model"],
                    "timeout_seconds": 5,
                }
            },
            "default_upstream": "fake",
            "teams": {
                "solver-a": {
                    "token_sha256": hash_token(TOKEN_A),
                    "allowed_models": ["qwen3:8b"],
                    "budgets": {
                        "max_requests": 5,
                        "max_total_tokens": 1000,
                        "max_wall_seconds": 60,
                    },
                },
                "solver-b": {
                    "token_sha256": hash_token(TOKEN_B),
                    "allowed_models": ["qwen3:8b"],
                    "budgets": {
                        "max_requests": 5,
                        "max_total_tokens": 1000,
                        "max_wall_seconds": 60,
                    },
                },
            },
            "limits": {"max_request_bytes": 4096, "max_response_bytes": 8192},
            "audit": {
                "path": str(self.tmp_path / "audit.jsonl"),
                "log_prompts": True,
                "max_payload_chars": 100000,
            },
            "budgets_db": str(self.tmp_path / "budgets.sqlite3"),
            "server": {"host": "127.0.0.1", "port": 8080},
        }
        config.update(overrides)
        return config

    def open_client(self, config: dict | None = None) -> TestClient:
        data = config if config is not None else self.make_config()
        config_path = self.tmp_path / "config.json"
        config_path.write_text(json.dumps(data), encoding="utf-8")
        app = create_app(str(config_path), clock=lambda: self.now[0])
        self.client_cm = TestClient(app)
        client = self.client_cm.__enter__()
        self.addCleanup(self._close_client)
        return client

    def _close_client(self) -> None:
        if self.client_cm is not None:
            self.client_cm.__exit__(None, None, None)
            self.client_cm = None

    def headers(self, token: str = TOKEN_A) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def request_body(self, **extra: object) -> dict:
        body = {
            "model": "qwen3:8b",
            "messages": [{"role": "user", "content": "hello"}],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": "bash",
                        "description": "run a shell command",
                        "parameters": {"type": "object", "properties": {"command": {"type": "string"}}},
                    },
                }
            ],
        }
        body.update(extra)
        return body

    def read_audit(self) -> list[dict]:
        path = self.tmp_path / "audit.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_healthz(self) -> None:
        client = self.open_client()
        response = client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_token_helpers(self) -> None:
        self.assertEqual(hash_token("abc"), hashlib.sha256(b"abc").hexdigest())
        token = generate_token()
        self.assertTrue(token.startswith("ctfg_"))
        self.assertEqual(len(hash_token(token)), 64)

    def test_auth_failure_is_rejected_and_audited_without_secrets(self) -> None:
        client = self.open_client()
        missing = client.post("/v1/chat/completions", json=self.request_body())
        wrong = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers("not-a-token"))
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(missing.json()["error"]["type"], "unauthorized")
        self.assertEqual(missing.headers.get("www-authenticate"), "Bearer")
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(len(self.upstream.requests), 0)
        audit_text = (self.tmp_path / "audit.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("not-a-token", audit_text)
        self.assertNotIn(TOKEN_A, audit_text)
        entries = self.read_audit()
        self.assertEqual([entry["status"] for entry in entries], [401, 401])
        self.assertTrue(all(entry["error"] == "unauthorized" for entry in entries))
        self.assertTrue(all(entry["team_id"] is None for entry in entries))

    def test_successful_passthrough_preserves_tool_calls_and_uses_upstream_key(self) -> None:
        config = self.make_config()
        config["upstreams"]["fake"]["api_key_env"] = "TEST_UPSTREAM_KEY"
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        body = self.request_body(temperature=0.1)
        with patch.dict(os.environ, {"TEST_UPSTREAM_KEY": "sk-upstream-secret"}):
            client = self.open_client(config)
            response = client.post("/v1/chat/completions", json=body, headers=self.headers())

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), SUCCESS_RESPONSE)
        self.assertEqual(len(self.upstream.requests), 1)
        forwarded = self.upstream.requests[0]
        self.assertEqual(forwarded["path"], "/v1/chat/completions")
        self.assertEqual(forwarded["json"], body)
        self.assertEqual(forwarded["headers"]["authorization"], "Bearer sk-upstream-secret")
        self.assertNotEqual(forwarded["headers"]["authorization"], f"Bearer {TOKEN_A}")
        self.assertEqual(response.json()["choices"][0]["message"]["tool_calls"][0]["function"]["name"], "bash")

        audit_text = (self.tmp_path / "audit.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(TOKEN_A, audit_text)
        self.assertNotIn("sk-upstream-secret", audit_text)
        entries = self.read_audit()
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["team_id"], "solver-a")
        self.assertEqual(entry["status"], 200)
        self.assertEqual(entry["upstream"], "fake")
        self.assertEqual(entry["model"], "qwen3:8b")
        self.assertEqual(entry["usage"], {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10})
        self.assertEqual(entry["request"], body)
        self.assertEqual(entry["response"], SUCCESS_RESPONSE)
        for key in ("timestamp", "request_id", "latency_ms"):
            self.assertIn(key, entry)

    def test_audit_can_omit_prompt_and_response(self) -> None:
        config = self.make_config()
        config["audit"]["log_prompts"] = False
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        client = self.open_client(config)
        response = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        self.assertEqual(response.status_code, 200)
        entry = self.read_audit()[0]
        self.assertNotIn("request", entry)
        self.assertNotIn("response", entry)

    def test_model_allowlist_rejects_and_does_not_consume_request_budget(self) -> None:
        client = self.open_client()
        denied = client.post(
            "/v1/chat/completions",
            json=self.request_body(model="other-model"),
            headers=self.headers(),
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"]["type"], "model_not_allowed")
        self.assertEqual(len(self.upstream.requests), 0)
        self.now[0] = 1001.0
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        allowed = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(len(self.upstream.requests), 1)
        entry = self.read_audit()[0]
        self.assertEqual(entry["status"], 403)
        self.assertEqual(entry["error"], "model_not_allowed")

    def test_streaming_is_rejected_before_upstream_call(self) -> None:
        client = self.open_client()
        response = client.post(
            "/v1/chat/completions",
            json=self.request_body(stream=True),
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["type"], "stream_not_supported")
        self.assertEqual(len(self.upstream.requests), 0)
        self.assertEqual(self.read_audit()[0]["status"], 400)

    def test_request_validation(self) -> None:
        client = self.open_client()
        bad_json = client.post(
            "/v1/chat/completions",
            content=b"{not json",
            headers={**self.headers(), "Content-Type": "application/json"},
        )
        no_model = client.post(
            "/v1/chat/completions",
            json={"messages": []},
            headers=self.headers(),
        )
        too_large = client.post(
            "/v1/chat/completions",
            content=b"x" * 5000,
            headers={**self.headers(), "Content-Type": "application/json"},
        )
        self.assertEqual(bad_json.status_code, 400)
        self.assertEqual(no_model.status_code, 400)
        self.assertEqual(too_large.status_code, 413)
        self.assertEqual(len(self.upstream.requests), 0)

    def test_max_requests_budget(self) -> None:
        config = self.make_config()
        config["teams"]["solver-a"]["budgets"]["max_requests"] = 1
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        client = self.open_client(config)
        first = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        second = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        error = second.json()["error"]
        self.assertEqual(error["type"], "budget_exceeded")
        self.assertEqual(error["code"], "max_requests")
        self.assertEqual(len(self.upstream.requests), 1)
        self.assertEqual(self.read_audit()[-1]["status"], 429)

    def test_max_total_tokens_budget(self) -> None:
        config = self.make_config()
        config["teams"]["solver-a"]["budgets"]["max_total_tokens"] = 10
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        client = self.open_client(config)
        first = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        second = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertEqual(second.json()["error"]["code"], "max_total_tokens")
        self.assertEqual(len(self.upstream.requests), 1)

    def test_max_wall_seconds_budget_starts_at_first_forwarded_request(self) -> None:
        config = self.make_config()
        config["teams"]["solver-a"]["budgets"]["max_wall_seconds"] = 5
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        client = self.open_client(config)
        self.now[0] = 2000.0
        first = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        self.assertEqual(first.status_code, 200)
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        self.now[0] = 2004.9
        second = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        # First request used 10 tokens and 1 request; wall clock has not expired yet.
        self.assertEqual(second.status_code, 200)
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        self.now[0] = 2005.0
        third = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        self.assertEqual(third.status_code, 429)
        self.assertEqual(third.json()["error"]["code"], "max_wall_seconds")

    def test_missing_upstream_api_key_returns_503_without_consuming_request(self) -> None:
        config = self.make_config()
        config["upstreams"]["fake"]["api_key_env"] = "MISSING_UPSTREAM_KEY_FOR_TEST"
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        client = self.open_client(config)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MISSING_UPSTREAM_KEY_FOR_TEST", None)
            denied = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        self.assertEqual(denied.status_code, 503)
        self.assertEqual(denied.json()["error"]["type"], "upstream_not_configured")
        self.assertEqual(len(self.upstream.requests), 0)
        # Adding the key should allow the first real request (budget was untouched).
        with patch.dict(os.environ, {"MISSING_UPSTREAM_KEY_FOR_TEST": "now-present"}):
            allowed = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        self.assertEqual(allowed.status_code, 200)

    def test_upstream_error_is_sanitized(self) -> None:
        self.upstream.queue_response(500, {"error": "upstream-secret plaintext"})
        client = self.open_client()
        response = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers())
        self.assertEqual(response.status_code, 502)
        payload = response.json()
        self.assertEqual(payload["error"]["type"], "upstream_error")
        self.assertEqual(payload["error"]["upstream_status"], 500)
        self.assertNotIn("upstream-secret plaintext", response.text)
        entry = self.read_audit()[0]
        self.assertEqual(entry["status"], 502)
        self.assertEqual(entry["upstream_status"], 500)
        self.assertNotIn("upstream-secret plaintext", json.dumps(entry))

    def test_extract_usage_handles_missing_and_odd_values(self) -> None:
        self.assertEqual(
            extract_usage({"usage": {"prompt_tokens": 4, "completion_tokens": 2}}),
            {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
        )
        self.assertEqual(
            extract_usage({"usage": {"prompt_tokens": -1, "completion_tokens": True, "total_tokens": 99}}),
            {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 99},
        )
        self.assertEqual(
            extract_usage({}),
            {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        )

    def test_example_config_loads_offline(self) -> None:
        config = load_config(ROOT / "gateway" / "config.example.json")
        self.assertEqual(config.default_upstream, "ollama")
        self.assertIn("solver-a", config.teams)
        self.assertEqual(len(config.teams), 4)
        self.assertTrue(str(config.audit.path).endswith("audit.jsonl"))

    def test_invalid_config_is_rejected(self) -> None:
        with self.assertRaises(ConfigError):
            load_config(self.tmp_path / "does-not-exist.json")
        config = self.make_config()
        config["teams"]["solver-a"]["token_sha256"] = "not-a-hash"
        config_path = self.tmp_path / "bad.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(config_path)
        bad_map = self.make_config()
        bad_map["upstreams"]["fake"]["model_map"] = {"not-in-models": "target"}
        config_path.write_text(json.dumps(bad_map), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(config_path)

    def test_yaml_config_loads(self) -> None:
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is not installed")
        config_path = self.tmp_path / "config.yaml"
        config_path.write_text(yaml.safe_dump(self.make_config()), encoding="utf-8")
        config = load_config(config_path)
        self.assertEqual(config.server.port, 8080)
        self.assertEqual(config.upstreams["fake"].name, "fake")

    def test_budgets_are_isolated_per_team(self) -> None:
        config = self.make_config()
        config["teams"]["solver-a"]["budgets"]["max_requests"] = 1
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        client = self.open_client(config)
        first_a = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers(TOKEN_A))
        second_a = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers(TOKEN_A))
        first_b = client.post("/v1/chat/completions", json=self.request_body(), headers=self.headers(TOKEN_B))
        self.assertEqual(first_a.status_code, 200)
        self.assertEqual(second_a.status_code, 429)
        self.assertEqual(first_b.status_code, 200)
        self.assertEqual(len(self.upstream.requests), 2)

    def test_model_map_routes_roles_to_different_upstreams_and_models(self) -> None:
        other = FakeUpstream()
        self.addCleanup(other.close)
        config = self.make_config()
        config["upstreams"] = {
            "role_solver_a": {
                "base_url": self.upstream.base_url,
                "api_key_env": None,
                "models": ["qwen3:8b", "deepseek-chat"],
                "model_map": {"qwen3:8b": "deepseek-chat"},
                "timeout_seconds": 5,
            },
            "role_solver_b": {
                "base_url": other.base_url,
                "api_key_env": None,
                "models": ["qwen3:8b", "gpt-4o-mini"],
                "model_map": {"qwen3:8b": "gpt-4o-mini"},
                "timeout_seconds": 5,
            },
        }
        config["default_upstream"] = "role_solver_a"
        config["teams"]["solver-a"]["allowed_models"] = ["qwen3:8b", "deepseek-chat"]
        config["teams"]["solver-a"]["allowed_upstreams"] = ["role_solver_a"]
        config["teams"]["solver-b"]["allowed_models"] = ["qwen3:8b", "gpt-4o-mini"]
        config["teams"]["solver-b"]["allowed_upstreams"] = ["role_solver_b"]
        self.upstream.queue_response(200, SUCCESS_RESPONSE)
        other.queue_response(200, SUCCESS_RESPONSE)
        client = self.open_client(config)

        body = self.request_body(temperature=0.1)
        response_a = client.post("/v1/chat/completions", json=body, headers=self.headers(TOKEN_A))
        response_b = client.post("/v1/chat/completions", json=body, headers=self.headers(TOKEN_B))

        self.assertEqual(response_a.status_code, 200, response_a.text)
        self.assertEqual(response_b.status_code, 200, response_b.text)
        self.assertEqual(len(self.upstream.requests), 1)
        self.assertEqual(len(other.requests), 1)
        forwarded_a = self.upstream.requests[0]["json"]
        forwarded_b = other.requests[0]["json"]
        self.assertEqual(forwarded_a["model"], "deepseek-chat")
        self.assertEqual(forwarded_b["model"], "gpt-4o-mini")
        self.assertEqual(forwarded_a["messages"], body["messages"])
        self.assertEqual(forwarded_a["temperature"], 0.1)
        self.assertEqual(forwarded_b["tools"], body["tools"])
        entries = self.read_audit()
        self.assertEqual([entry["team_id"] for entry in entries], ["solver-a", "solver-b"])
        self.assertEqual([entry["model"] for entry in entries], ["qwen3:8b", "qwen3:8b"])
        self.assertEqual([entry["upstream_model"] for entry in entries], ["deepseek-chat", "gpt-4o-mini"])
        self.assertEqual([entry["upstream"] for entry in entries], ["role_solver_a", "role_solver_b"])


if __name__ == "__main__":
    unittest.main()
