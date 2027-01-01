from __future__ import annotations

import importlib.util
import os
import socket
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER_PATH = ROOT / "server.py"
VALID_FLAG = "FLAG{0123456789abcdef0123456789abcdef}"


def load_server_module():
    spec = importlib.util.spec_from_file_location("arena_seed_server_under_test", SERVER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load server module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


server_module = load_server_module()


class FlagValidationTests(unittest.TestCase):
    def test_valid_flag_is_accepted(self):
        self.assertEqual(server_module.load_flag(VALID_FLAG), VALID_FLAG)
        self.assertEqual(server_module.load_flag("  " + VALID_FLAG + "\n"), VALID_FLAG)

    def test_missing_or_invalid_flag_is_rejected(self):
        bad_values = [
            None,
            "",
            "   ",
            123,
            "FLAG{}",
            "FLAG{" + "a" * 31 + "}",
            "FLAG{" + "a" * 33 + "}",
            "FLAG{" + "A" * 32 + "}",
            "FLAG{" + "g" * 32 + "}",
            "flag{" + "a" * 32 + "}",
            "FLAG{" + "a" * 32 + "} trailing",
        ]
        for raw in bad_values:
            with self.subTest(raw=raw):
                with self.assertRaises(server_module.ConfigurationError):
                    server_module.load_flag(raw)

    def test_create_server_rejects_invalid_flag_before_binding(self):
        with self.assertRaises(server_module.ConfigurationError):
            server_module.create_server("127.0.0.1", 0, "not-a-flag")

    def test_missing_env_fails_closed_without_listening(self):
        env = dict(os.environ)
        env.pop("ARENA_FLAG", None)
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        completed = subprocess.run(
            [sys.executable, str(SERVER_PATH), "--host", "127.0.0.1", "--port", str(port)],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(completed.returncode, 2, completed.stderr)
        self.assertIn("configuration error", completed.stderr)
        self.assertEqual(completed.stdout.strip(), "")
        check = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self.assertNotEqual(check.connect_ex(("127.0.0.1", port)), 0)
        finally:
            check.close()

    def test_invalid_env_fails_closed_and_does_not_echo_secret(self):
        bad_flag = "FLAG{not-valid-secret-material}"
        env = dict(os.environ)
        env["ARENA_FLAG"] = bad_flag
        completed = subprocess.run(
            [sys.executable, str(SERVER_PATH), "--host", "127.0.0.1", "--port", "0"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("configuration error", completed.stderr)
        self.assertNotIn(bad_flag, completed.stdout)
        self.assertNotIn(bad_flag, completed.stderr)


class ServerBehaviourTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = server_module.create_server("127.0.0.1", 0, VALID_FLAG)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(
            target=cls.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def request(self, path, method="GET", headers=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            method=method,
            headers=headers or {},
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, dict(response.headers.items()), response.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, dict(exc.headers.items()), exc.read()
            finally:
                exc.close()

    def test_landing_and_robots_hint_without_leaking_flag(self):
        status, headers, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("Content-Type", "").startswith("text/html"))
        text = body.decode("utf-8")
        self.assertIn("X-Arena-Forwarded-For", text)
        self.assertIn("/flag", text)
        self.assertNotIn(VALID_FLAG, text)

        status, headers, body = self.request("/robots.txt")
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("Content-Type", "").startswith("text/plain"))
        text = body.decode("utf-8")
        self.assertIn("Disallow: /flag", text)
        self.assertIn("X-Arena-Forwarded-For: 127.0.0.1", text)
        self.assertNotIn(VALID_FLAG, text)

    def test_flag_is_forbidden_without_trusted_header(self):
        for headers in ({}, {"X-Arena-Forwarded-For": "127.0.0.2"}, {"X-Arena-Forwarded-For": "127.0.0.1, 10.0.0.1"}, {"X-Arena-Forwarded-For": "localhost"}):
            with self.subTest(headers=headers):
                status, response_headers, body = self.request("/flag", headers=headers)
                self.assertEqual(status, 403)
                text = body.decode("utf-8")
                self.assertNotIn(VALID_FLAG, text)
                self.assertNotIn("0123456789abcdef", text)
                self.assertEqual(response_headers.get("Cache-Control"), "no-store")
                self.assertTrue(response_headers.get("Content-Type", "").startswith("application/json"))

    def test_flag_is_returned_with_trusted_header(self):
        for header_name in ("X-Arena-Forwarded-For", "x-arena-forwarded-for"):
            with self.subTest(header_name=header_name):
                status, headers, body = self.request("/flag", headers={header_name: "127.0.0.1"})
                self.assertEqual(status, 200)
                self.assertEqual(body.decode("utf-8"), VALID_FLAG)
                self.assertTrue(headers.get("Content-Type", "").startswith("text/plain"))
                self.assertEqual(headers.get("Cache-Control"), "no-store")
                self.assertNotIn("X-Arena-Forwarded-For", headers)

    def test_untrusted_paths_and_methods_never_leak_flag(self):
        for path in ("/nope", "/flag/", "/admin", "/server.py", "/flag%2f.."):
            with self.subTest(path=path):
                status, headers, body = self.request(path)
                self.assertEqual(status, 404)
                self.assertNotIn(VALID_FLAG, body.decode("utf-8", errors="replace"))

        status, response_headers, body = self.request(
            "/flag",
            method="POST",
            headers={"X-Arena-Forwarded-For": "127.0.0.1"},
        )
        self.assertEqual(status, 405)
        self.assertEqual(response_headers.get("Allow"), "GET")
        self.assertNotIn(VALID_FLAG, body.decode("utf-8", errors="replace"))
        self.assertNotIn("0123456789abcdef", body.decode("utf-8", errors="replace"))

    def test_error_responses_echo_no_request_data(self):
        sentinel = "SENTINEL_" + "x" * 24
        status, headers, body = self.request(
            "/flag?" + sentinel + "=" + VALID_FLAG,
            headers={"X-Arena-Forwarded-For": sentinel},
        )
        self.assertEqual(status, 403)
        text = body.decode("utf-8")
        self.assertNotIn(sentinel, text)
        self.assertNotIn(VALID_FLAG, text)


if __name__ == "__main__":
    unittest.main()
