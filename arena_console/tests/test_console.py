from __future__ import annotations

import hashlib
import json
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

import arena_console.app as console_app  # noqa: E402
from arena_console.ai_profiles import (  # noqa: E402
    ROLE_IDS,
    apply_profiles_to_round,
    key_path,
    load_profiles,
    profiles_path,
    public_roles,
    read_key,
    save_role_profiles,
    validate_role_settings,
)
from gateway.config import config_from_dict  # noqa: E402


def make_settings(role_id: str, **overrides: object) -> dict:
    payload: dict = {
        "id": role_id,
        "provider": "openai_compatible",
        "base_url": "https://api.example.test/v1",
        "model": f"{role_id}-model",
        "timeout_seconds": 120,
    }
    payload.update(overrides)
    return payload


def token_digest(team_id: str) -> str:
    return hashlib.sha256(f"token-for-{team_id}".encode("utf-8")).hexdigest()


def write_gateway_fixture(
    rounds_dir: Path,
    round_id: str = "round-t",
    *,
    include_setter: bool = True,
    legacy_console: bool = False,
) -> Path:
    round_dir = rounds_dir / round_id
    (round_dir / "gateway").mkdir(parents=True, exist_ok=True)
    (round_dir / "seed-src").mkdir(parents=True, exist_ok=True)
    teams: dict[str, dict] = {
        "solver-a": {
            "token_sha256": token_digest("solver-a"),
            "allowed_models": ["qwen3:8b"],
            "allowed_upstreams": ["console_llm" if legacy_console else "ollama"],
            "budgets": {"max_requests": 5, "max_total_tokens": 1000, "max_wall_seconds": 60},
        },
        "solver-b": {
            "token_sha256": token_digest("solver-b"),
            "allowed_models": ["qwen3:8b"],
            "allowed_upstreams": ["console_llm" if legacy_console else "ollama"],
            "budgets": {"max_requests": 5, "max_total_tokens": 1000, "max_wall_seconds": 60},
        },
        "judge-ai": {
            "token_sha256": token_digest("judge-ai"),
            "allowed_models": ["qwen3:8b"],
            "allowed_upstreams": ["console_llm" if legacy_console else "ollama"],
            "budgets": {"max_requests": 5, "max_total_tokens": 1000, "max_wall_seconds": 60},
        },
    }
    vms = ["solver-a", "solver-b", "judge"]
    if include_setter:
        teams["setter-ai"] = {
            "token_sha256": token_digest("setter-ai"),
            "allowed_models": ["qwen3:8b"],
            "allowed_upstreams": ["console_llm" if legacy_console else "ollama"],
            "budgets": {"max_requests": 5, "max_total_tokens": 1000, "max_wall_seconds": 60},
        }
        vms.append("setter")
    upstreams: dict = {
        "ollama": {
            "base_url": "http://127.0.0.1:11434/v1",
            "api_key_env": None,
            "models": ["qwen3:8b"],
            "timeout_seconds": 300,
        }
    }
    if legacy_console:
        upstreams["console_llm"] = {
            "base_url": "https://old.example.test/v1",
            "api_key_env": None,
            "models": ["qwen3:8b"],
            "timeout_seconds": 120,
        }
        upstreams["console_stale"] = {
            "base_url": "https://stale.example.test/v1",
            "api_key_env": None,
            "models": ["qwen3:8b"],
            "timeout_seconds": 120,
        }
        upstreams.pop("ollama")
    config = {
        "upstreams": upstreams,
        "default_upstream": "console_llm" if legacy_console else "ollama",
        "teams": teams,
        "limits": {"max_request_bytes": 1048576, "max_response_bytes": 8388608},
        "audit": {"path": "audit.jsonl", "log_prompts": True, "max_payload_chars": 100000},
        "budgets_db": "budgets.sqlite3",
        "server": {"host": "127.0.0.1", "port": 8080},
    }
    (round_dir / "gateway" / "config.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    for vm in vms:
        seed = (
            "#cloud-config\nwrite_files:\n- path: /etc/ctfarena/agent.env\n  content: |\n"
            "    ARENA_MODEL=qwen3:8b\n    ARENA_ROUND_ID=" + round_id + "\n"
        )
        (round_dir / "seed-src" / f"arena-{vm}.user-data.yaml").write_text(seed, encoding="utf-8")
    return round_dir


class FakeModelServer:
    """Minimal OpenAI-compatible endpoint recording headers and bodies."""

    def __init__(self) -> None:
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
                response = {
                    "id": "chatcmpl-console-test",
                    "object": "chat.completion",
                    "created": 0,
                    "model": (body or {}).get("model"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "OK"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
                }
                encoded = json.dumps(response).encode("utf-8")
                self.send_response(200)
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
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class ConsoleProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.console_dir = self.root / "console"
        self.rounds_dir = self.root / "rounds"
        self.backup_dir = self.console_dir / "backups"
        self.console_dir.mkdir(parents=True)
        self.rounds_dir.mkdir(parents=True)

    def _validate(self, payload: dict) -> dict:
        return validate_role_settings(
            provider=payload["provider"],
            base_url=payload["base_url"],
            model=payload["model"],
            timeout_seconds=payload["timeout_seconds"],
            api_key=payload.get("api_key"),
            clear_key=bool(payload.get("clear_key")),
        )

    def test_role_profiles_and_keys_are_independent_and_never_public(self) -> None:
        save_role_profiles(
            self.console_dir,
            {
                "setter": self._validate(make_settings("setter", api_key="sk-setter-secret", model="deepseek-chat")),
                "solver-a": self._validate(make_settings("solver-a", api_key="sk-solver-a-secret")),
                "solver-b": self._validate(make_settings("solver-b", provider="ollama", base_url="http://127.0.0.1:11434/v1", model="qwen3:8b")),
                "judge": self._validate(make_settings("judge", api_key="sk-judge-secret", base_url="https://judge.example.test")),
            },
        )
        roles = public_roles(self.console_dir)
        by_id = {role["id"]: role for role in roles}
        self.assertEqual(tuple(by_id), ROLE_IDS)
        self.assertTrue(by_id["setter"]["has_key"])
        self.assertTrue(by_id["solver-a"]["has_key"])
        self.assertFalse(by_id["solver-b"]["has_key"])
        self.assertTrue(by_id["judge"]["has_key"])
        self.assertEqual(by_id["setter"]["model"], "deepseek-chat")
        self.assertEqual(by_id["judge"]["base_url"], "https://judge.example.test/v1")
        self.assertNotIn("api_key", json.dumps(roles))
        self.assertNotIn("sk-", json.dumps(roles))
        self.assertEqual(read_key(self.console_dir, "setter"), "sk-setter-secret")
        self.assertEqual(read_key(self.console_dir, "judge"), "sk-judge-secret")
        stored = profiles_path(self.console_dir).read_text(encoding="utf-8")
        self.assertNotIn("sk-", stored)
        self.assertNotIn("secret", stored)

        # Clearing one role's key must not touch another role.
        save_role_profiles(self.console_dir, {"solver-a": self._validate(make_settings("solver-a", clear_key=True))})
        self.assertFalse(public_roles(self.console_dir)[1]["has_key"])
        self.assertEqual(read_key(self.console_dir, "setter"), "sk-setter-secret")
        self.assertFalse(key_path(self.console_dir, "solver-a").exists())

    def test_apply_generates_per_role_upstreams_model_map_and_backups(self) -> None:
        round_dir = write_gateway_fixture(self.rounds_dir)
        cfg_path = round_dir / "gateway" / "config.json"
        original = json.loads(cfg_path.read_text(encoding="utf-8"))

        profiles = {
            "setter": self._validate(make_settings("setter", api_key="sk-setter-secret", model="deepseek-chat")),
            "solver-a": self._validate(make_settings("solver-a", api_key="sk-solver-a-secret", model="solver-a-model", base_url="https://api.example.test/v1")),
            "solver-b": self._validate(make_settings("solver-b", provider="ollama", base_url="http://127.0.0.1:11434/v1", model="qwen3:8b")),
            "judge": self._validate(make_settings("judge", api_key="sk-judge-secret", model="judge-model", base_url="https://judge.example.test/v1")),
        }
        save_role_profiles(self.console_dir, profiles)
        saved_profiles = load_profiles(self.console_dir)["roles"]
        result = apply_profiles_to_round(round_dir, self.console_dir, saved_profiles, self.backup_dir)
        self.assertTrue(result["changed"])
        self.assertEqual(set(result["roles"]), set(ROLE_IDS))
        self.assertEqual(json.loads(Path(result["backup"]).read_text(encoding="utf-8")), original)

        updated = json.loads(cfg_path.read_text(encoding="utf-8"))
        config_from_dict(updated, base_dir=cfg_path.parent)  # must parse with the real gateway parser
        upstreams = updated["upstreams"]
        self.assertEqual(
            set(upstreams),
            {"ollama", "console_setter", "console_solver_a", "console_solver_b", "console_judge"},
        )
        self.assertEqual(updated["default_upstream"], "ollama")
        team_upstreams = {
            "setter-ai": "console_setter",
            "solver-a": "console_solver_a",
            "solver-b": "console_solver_b",
            "judge-ai": "console_judge",
        }
        for team_id, upstream_name in team_upstreams.items():
            self.assertEqual(updated["teams"][team_id]["allowed_upstreams"], [upstream_name])
        self.assertEqual(updated["teams"]["setter-ai"]["allowed_models"], ["qwen3:8b", "deepseek-chat"])
        self.assertEqual(upstreams["console_setter"]["model_map"], {"qwen3:8b": "deepseek-chat"})
        self.assertEqual(upstreams["console_setter"]["models"], ["qwen3:8b", "deepseek-chat"])
        self.assertEqual(upstreams["console_solver_a"]["model_map"], {"qwen3:8b": "solver-a-model"})
        self.assertEqual(upstreams["console_judge"]["base_url"], "https://judge.example.test/v1")
        self.assertEqual(upstreams["console_judge"]["timeout_seconds"], 120)
        # A role whose target equals the baked model needs no alias.
        self.assertNotIn("model_map", upstreams["console_solver_b"])
        self.assertEqual(upstreams["console_solver_b"]["models"], ["qwen3:8b"])

        # Key files are referenced by relative path, never by value.
        for role_id, team_upstream in (
            ("setter", "console_setter"),
            ("solver-a", "console_solver_a"),
            ("judge", "console_judge"),
        ):
            api_key_file = upstreams[team_upstream]["api_key_file"]
            self.assertFalse(Path(api_key_file).is_absolute())
            self.assertEqual((cfg_path.parent / api_key_file).resolve(), key_path(self.console_dir, role_id).resolve())
        self.assertNotIn("api_key_file", upstreams["console_solver_b"])
        text = cfg_path.read_text(encoding="utf-8")
        for secret in ("sk-setter-secret", "sk-solver-a-secret", "sk-judge-secret", "sk-"):
            self.assertNotIn(secret, text)

        # Changing one role and re-applying is idempotent and keeps the baked name stable.
        profiles["setter"] = self._validate(make_settings("setter", api_key="sk-setter-secret", model="setter-v2"))
        save_role_profiles(self.console_dir, {"setter": profiles["setter"]})
        apply_profiles_to_round(round_dir, self.console_dir, load_profiles(self.console_dir)["roles"], self.backup_dir)
        updated2 = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(updated2["upstreams"]["console_setter"]["models"], ["qwen3:8b", "setter-v2"])
        self.assertEqual(updated2["upstreams"]["console_setter"]["model_map"], {"qwen3:8b": "setter-v2"})
        self.assertEqual(updated2["teams"]["setter-ai"]["allowed_models"], ["qwen3:8b", "setter-v2"])

    def test_apply_handles_round_without_setter_and_legacy_console_upstreams(self) -> None:
        round_dir = write_gateway_fixture(self.rounds_dir, "round-legacy", include_setter=False, legacy_console=True)
        cfg_path = round_dir / "gateway" / "config.json"
        profiles = {
            role_id: self._validate(make_settings(role_id, api_key=f"sk-{role_id}-secret"))
            for role_id in ("setter", "solver-a", "solver-b", "judge")
        }
        save_role_profiles(self.console_dir, profiles)
        apply_profiles_to_round(round_dir, self.console_dir, load_profiles(self.console_dir)["roles"], self.backup_dir)
        updated = json.loads(cfg_path.read_text(encoding="utf-8"))
        config_from_dict(updated, base_dir=cfg_path.parent)
        self.assertNotIn("setter-ai", updated["teams"])
        self.assertNotIn("console_setter", updated["upstreams"])
        self.assertNotIn("console_llm", updated["upstreams"])
        self.assertNotIn("console_stale", updated["upstreams"])
        self.assertIn("console_solver_a", updated["upstreams"])
        self.assertIn("console_judge", updated["upstreams"])
        self.assertEqual(updated["default_upstream"], "console_solver_a")

        # A round created before per-role support may lack a setter team; round1
        # also has no judge VM seed, so the old allowed model must remain usable.
        result = apply_profiles_to_round(round_dir, self.console_dir, load_profiles(self.console_dir)["roles"], self.backup_dir)
        self.assertEqual(set(result["roles"]), {"solver-a", "solver-b", "judge"})


class ConsoleApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.console_dir = self.root / "console"
        self.rounds_dir = self.root / "rounds"
        self.backup_dir = self.console_dir / "backups"
        self.console_dir.mkdir(parents=True)
        self.rounds_dir.mkdir(parents=True)
        self.round_dir = write_gateway_fixture(self.rounds_dir, "round-api")
        self.server_a = FakeModelServer()
        self.server_b = FakeModelServer()
        self.addCleanup(self.server_a.close)
        self.addCleanup(self.server_b.close)
        self.patcher = patch.multiple(
            console_app,
            ROUNDS_DIR=self.rounds_dir,
            CONSOLE_DIR=self.console_dir,
            BACKUP_DIR=self.backup_dir,
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.client_cm = TestClient(console_app.app)
        self.client = self.client_cm.__enter__()
        self.addCleanup(lambda: self.client_cm.__exit__(None, None, None))

    def test_settings_api_tests_each_role_and_applies_independently(self) -> None:
        settings = self.client.get("/api/settings")
        self.assertEqual(settings.status_code, 200)
        initial = settings.json()
        self.assertEqual([role["id"] for role in initial["roles"]], list(ROLE_IDS))
        self.assertTrue(all(role["provider"] == "ollama" and not role["has_key"] for role in initial["roles"]))
        self.assertEqual(initial["gateway_configs"][0]["round_id"], "round-api")
        self.assertFalse(initial["gateway_configs"][0]["roles"]["solver-a"]["managed"])

        # Connection test uses the submitted key and never returns it.
        setter_test = self.client.post(
            "/api/settings/test",
            json={
                "role": "setter",
                "provider": "openai_compatible",
                "base_url": self.server_a.base_url,
                "model": "deepseek-chat",
                "timeout_seconds": 30,
                "api_key": "sk-setter-secret",
            },
        )
        self.assertEqual(setter_test.status_code, 200, setter_test.text)
        self.assertTrue(setter_test.json()["ok"])
        self.assertNotIn("sk-setter-secret", setter_test.text)
        self.assertEqual(len(self.server_a.requests), 1)
        self.assertEqual(self.server_a.requests[0]["headers"].get("authorization"), "Bearer sk-setter-secret")
        self.assertEqual(self.server_a.requests[0]["json"]["model"], "deepseek-chat")

        invalid = self.client.post(
            "/api/settings/test",
            json={"role": "unknown", "provider": "ollama", "base_url": self.server_a.base_url, "model": "x", "timeout_seconds": 30},
        )
        self.assertEqual(invalid.status_code, 400)
        bad_url = self.client.post(
            "/api/settings/test",
            json={"role": "judge", "provider": "openai_compatible", "base_url": "ftp://bad", "model": "x", "timeout_seconds": 30},
        )
        self.assertEqual(bad_url.status_code, 400)

        payload = {
            "roles": [
                make_settings("setter", base_url=self.server_a.base_url, model="deepseek-chat", api_key="sk-setter-secret"),
                make_settings("solver-a", base_url=self.server_b.base_url, model="solver-a-model", api_key="sk-solver-a-secret"),
                make_settings("solver-b", provider="ollama", base_url=self.server_a.base_url, model="qwen3:8b"),
                make_settings("judge", base_url=self.server_b.base_url, model="judge-model", timeout_seconds=30, api_key="sk-judge-secret"),
            ],
            "apply_rounds": ["round-api"],
        }
        save = self.client.post("/api/settings/save", json=payload)
        self.assertEqual(save.status_code, 200, save.text)
        result = save.json()
        self.assertTrue(result["ok"])
        self.assertEqual(result["applied_rounds"], ["round-api"])
        self.assertTrue(result["restart_required"])
        self.assertEqual(set(result["applied_roles"]["round-api"]), set(ROLE_IDS))
        self.assertEqual(result["applied_roles"]["round-api"]["setter"]["target_model"], "deepseek-chat")
        self.assertEqual(len(result["backups"]), 1)
        self.assertTrue((self.root / result["backups"][0]).exists() or Path(result["backups"][0]).exists())
        for secret in ("sk-setter-secret", "sk-solver-a-secret", "sk-judge-secret"):
            self.assertNotIn(secret, save.text)
        # Key values never leak into the profiles file or gateway config.
        for path in (profiles_path(self.console_dir), self.round_dir / "gateway" / "config.json"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("sk-", text)
        self.assertEqual(read_key(self.console_dir, "setter"), "sk-setter-secret")
        self.assertEqual(read_key(self.console_dir, "solver-a"), "sk-solver-a-secret")
        self.assertEqual(read_key(self.console_dir, "solver-b"), "")
        self.assertEqual(read_key(self.console_dir, "judge"), "sk-judge-secret")

        after = self.client.get("/api/settings").json()
        gateway = after["gateway_configs"][0]
        for role_id in ROLE_IDS:
            self.assertTrue(gateway["roles"][role_id]["present"])
            self.assertTrue(gateway["roles"][role_id]["managed"])
        self.assertEqual(gateway["roles"]["setter"]["upstream"], "console_setter")
        self.assertEqual(gateway["roles"]["setter"]["target_models"], ["deepseek-chat"])
        self.assertEqual(gateway["roles"]["solver-a"]["target_models"], ["solver-a-model"])
        self.assertEqual(gateway["roles"]["solver-b"]["target_models"], ["qwen3:8b"])
        self.assertEqual(gateway["roles"]["judge"]["target_models"], ["judge-model"])
        self.assertNotIn("sk-", json.dumps(after))

        # Saved-key fallback: test with no api_key field for solver-a, after clearing input.
        self.server_b.requests.clear()
        fallback = self.client.post(
            "/api/settings/test",
            json={
                "role": "solver-a",
                "provider": "openai_compatible",
                "base_url": self.server_b.base_url,
                "model": "solver-a-model",
                "timeout_seconds": 30,
            },
        )
        self.assertEqual(fallback.status_code, 200)
        self.assertTrue(fallback.json()["ok"])
        self.assertEqual(self.server_b.requests[0]["headers"].get("authorization"), "Bearer sk-solver-a-secret")

        # Clearing the judge key removes only that role's key file.
        clear = self.client.post(
            "/api/settings/save",
            json={"roles": [make_settings("judge", base_url=self.server_b.base_url, model="judge-model", timeout_seconds=30, clear_key=True)]},
        )
        self.assertEqual(clear.status_code, 200, clear.text)
        self.assertFalse(read_key(self.console_dir, "judge"))
        self.assertEqual(read_key(self.console_dir, "setter"), "sk-setter-secret")

        # Unknown apply round is ignored; invalid role is rejected.
        ignored = self.client.post(
            "/api/settings/save",
            json={"roles": [make_settings("setter", base_url=self.server_a.base_url, model="deepseek-chat")], "apply_rounds": ["no-such-round"]},
        )
        self.assertEqual(ignored.status_code, 200)
        self.assertEqual(ignored.json()["ignored_rounds"], ["no-such-round"])
        duplicate = self.client.post(
            "/api/settings/save",
            json={"roles": [make_settings("setter"), make_settings("setter")]},
        )
        self.assertEqual(duplicate.status_code, 400)


if __name__ == "__main__":
    unittest.main()
