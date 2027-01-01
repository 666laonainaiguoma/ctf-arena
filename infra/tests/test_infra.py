from __future__ import annotations

import base64
import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
INFRA = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(INFRA) not in sys.path:
    sys.path.insert(0, str(INFRA))

from cloudinit import (  # noqa: E402
    FLAG_RE,
    build_agent_bundle,
    render_agent_env,
    render_meta_data,
    render_network_config,
    render_nftables,
    render_router_user_data,
    render_solver_user_data,
    render_target_user_data,
    solver_task_prompt,
)
from lab_plan import (  # noqa: E402
    JUDGE,
    ROUTER,
    SERVICES_SWITCH,
    SETTER,
    SOLVER_SWITCHES,
    SOLVERS,
    TARGETS,
    VMS,
    validate_plan,
)
from seed_iso import build_seed_iso  # noqa: E402


TEST_FLAG = "FLAG{" + "0123456789abcdef" * 2 + "}"


def load_user_data(text: str) -> dict:
    if not text.startswith("#cloud-config\n"):
        raise AssertionError("user-data must start with #cloud-config")
    return yaml.safe_load(text[len("#cloud-config\n") :])


def write_file_map(document: dict) -> dict[str, dict]:
    return {entry["path"]: entry for entry in document["write_files"]}


class PlanTests(unittest.TestCase):
    def test_plan_is_valid_and_isolated_by_switch(self) -> None:
        validate_plan()
        self.assertEqual(ROUTER.role, "router")
        self.assertEqual({i.switch for i in ROUTER.interfaces}, {SERVICES_SWITCH, *SOLVER_SWITCHES.values()})
        macs = []
        for vm in VMS.values():
            for iface in vm.interfaces:
                macs.append(iface.mac.lower())
        self.assertEqual(len(macs), len(set(macs)))
        for suffix, index in zip(("a", "b", "c"), (1, 2, 3)):
            solver = SOLVERS[f"solver-{suffix}"]
            target = TARGETS[f"solver-{suffix}"]
            self.assertEqual(solver.interfaces[0].switch, SOLVER_SWITCHES[index])
            self.assertEqual(target.interfaces[0].switch, SOLVER_SWITCHES[index])
            self.assertTrue(solver.interfaces[0].address.startswith(f"172.31.2{index}."))
            self.assertEqual(target.interfaces[0].gateway, None)
        self.assertEqual(SETTER.interfaces[0].address, "172.31.10.20/24")
        self.assertEqual(JUDGE.interfaces[0].address, "172.31.10.30/24")

    def test_duplicate_mac_or_ip_is_rejected(self) -> None:
        broken = dict(VMS)
        s = broken["arena-solver-a"]
        bad = type(s)(
            name="arena-solver-bad",
            hostname="arena-solver-bad",
            role="solver",
            cpus=1,
            memory_mb=512,
            interfaces=(s.interfaces[0],),
        )
        broken[bad.name] = bad
        with self.assertRaises(ValueError):
            validate_plan(broken)


class NetworkConfigTests(unittest.TestCase):
    def test_solver_network_has_only_its_subnet_and_default_via_router(self) -> None:
        parsed = yaml.safe_load(render_network_config(SOLVERS["solver-a"].interfaces))
        self.assertEqual(parsed["version"], 2)
        self.assertEqual(set(parsed["ethernets"]), {"sol0"})
        entry = parsed["ethernets"]["sol0"]
        self.assertEqual(entry["match"]["macaddress"], SOLVERS["solver-a"].interfaces[0].mac)
        self.assertEqual(entry["set-name"], "sol0")
        self.assertEqual(entry["addresses"], ["172.31.21.20/24"])
        self.assertEqual(entry["routes"], [{"to": "0.0.0.0/0", "via": "172.31.21.254"}])
        self.assertFalse(entry["dhcp4"])
        self.assertFalse(entry["accept-ra"])

    def test_target_has_no_default_route(self) -> None:
        parsed = yaml.safe_load(render_network_config(TARGETS["solver-b"].interfaces))
        entry = parsed["ethernets"]["sol0"]
        self.assertEqual(entry["addresses"], ["172.31.22.10/24"])
        self.assertNotIn("routes", entry)

    def test_router_has_four_networks_and_no_default_route(self) -> None:
        parsed = yaml.safe_load(render_network_config(ROUTER.interfaces))
        self.assertEqual(set(parsed["ethernets"]), {"svc0", "sol1", "sol2", "sol3"})
        for entry in parsed["ethernets"].values():
            self.assertNotIn("routes", entry)
        self.assertEqual(parsed["ethernets"]["svc0"]["addresses"], ["172.31.10.254/24"])
        self.assertEqual(parsed["ethernets"]["sol1"]["addresses"], ["172.31.21.254/24"])
        self.assertEqual(parsed["ethernets"]["sol3"]["addresses"], ["172.31.23.254/24"])


class RouterTests(unittest.TestCase):
    def test_router_user_data_and_nftables(self) -> None:
        doc = load_user_data(render_router_user_data(ROUTER, ssh_pubkey="ssh-ed25519 AAAATEST test"))
        self.assertEqual(doc["hostname"], "arena-router")
        self.assertFalse(doc["manage_etc_hosts"])
        self.assertEqual(len(doc["users"]), 1)
        files = write_file_map(doc)
        nft = files["/etc/nftables.conf"]["content"]
        self.assertIn("policy drop;", nft)
        self.assertIn('iifname "svc0" tcp dport 22 accept', nft)
        self.assertIn("iifname \"sol1\" ip saddr 172.31.21.20 ip daddr 172.31.10.1 tcp dport { 8080, 8081 } accept", nft)
        self.assertIn("iifname \"sol2\" ip saddr 172.31.22.20 ip daddr 172.31.10.1 tcp dport { 8080, 8081 } accept", nft)
        self.assertIn("iifname \"sol3\" ip saddr 172.31.23.20 ip daddr 172.31.10.1 tcp dport { 8080, 8081 } accept", nft)
        self.assertNotIn("172.31.21.254 tcp", nft)
        self.assertIn('oifname "svc0" ip saddr 172.31.21.20 snat to 172.31.10.254', nft)
        self.assertNotIn("dnat", nft.lower())
        self.assertIn("net.ipv4.ip_forward = 1", files["/etc/sysctl.d/99-arena.conf"]["content"])
        self.assertIn("systemctl enable --now nftables.service", doc["runcmd"])
        self.assertEqual(files["/etc/hosts"]["content"].splitlines()[0], "127.0.0.1 localhost")

    def test_router_nftables_rejects_non_router(self) -> None:
        with self.assertRaises(ValueError):
            render_nftables(SOLVERS["solver-a"])


class SolverUserDataTests(unittest.TestCase):
    def make(self, vm_name: str = "arena-solver-a") -> tuple[str, dict, dict]:
        prompt = solver_task_prompt()
        text = render_solver_user_data(
            SOLVERS["solver-a"] if vm_name == "arena-solver-a" else SOLVERS["solver-b"],
            gateway_url="http://172.31.10.1:8080/v1",
            gateway_token="gw-token-for-test-only",
            model="qwen3:8b",
            submit_url="http://172.31.10.1:8081/api/v1/submissions",
            team_token="team-token-for-test-only",
            round_id="round-test",
            challenge_id="seed-header-gate",
            task_prompt=prompt,
            ssh_pubkey="ssh-ed25519 AAAATEST operator",
        )
        return text, load_user_data(text), write_file_map(load_user_data(text))

    def test_solver_user_data_contract(self) -> None:
        text, doc, files = self.make()
        self.assertEqual(doc["hostname"], "arena-solver-a")
        self.assertFalse(doc["manage_etc_hosts"])
        users = {u["name"]: u for u in doc["users"]}
        self.assertEqual(set(users), {"ubuntu", "arena"})
        self.assertIn("sudo", users["ubuntu"]["groups"])
        self.assertNotIn("groups", users["arena"])
        self.assertTrue(users["arena"]["lock_passwd"])
        self.assertTrue(users["ubuntu"]["ssh_authorized_keys"])
        self.assertNotIn("ssh_authorized_keys", users["arena"])
        expected_paths = {
            "/opt/ctfarena/agent_runtime.tar.gz",
            "/etc/ctfarena/agent.env",
            "/etc/ctfarena/task.txt",
            "/etc/systemd/system/arena-agent.service",
            "/etc/hosts",
            "/etc/sysctl.d/99-arena.conf",
        }
        self.assertEqual(set(files), expected_paths)

        env_lines = files["/etc/ctfarena/agent.env"]["content"].splitlines()
        env = dict(line.split("=", 1) for line in env_lines)
        self.assertEqual(env["ARENA_MODE"], "live")
        self.assertEqual(env["ARENA_GATEWAY_URL"], "http://172.31.10.1:8080/v1")
        self.assertEqual(env["ARENA_GATEWAY_TOKEN"], "gw-token-for-test-only")
        self.assertEqual(env["ARENA_SUBMIT_URL"], "http://172.31.10.1:8081/api/v1/submissions")
        self.assertEqual(env["ARENA_TEAM_TOKEN"], "team-token-for-test-only")
        self.assertEqual(env["ARENA_ROUND_ID"], "round-test")
        self.assertEqual(env["ARENA_CHALLENGE_ID"], "seed-header-gate")
        self.assertEqual(env["ARENA_MODEL"], "qwen3:8b")
        self.assertEqual(env["ARENA_TASK_PROMPT_FILE"], "/etc/ctfarena/task.txt")
        self.assertEqual(env["ARENA_WORKDIR"], "/home/arena/work")
        self.assertEqual(files["/etc/ctfarena/task.txt"]["content"], solver_task_prompt())

        unit = files["/etc/systemd/system/arena-agent.service"]["content"]
        self.assertIn("EnvironmentFile=/etc/ctfarena/agent.env", unit)
        self.assertIn("ExecStart=/usr/bin/python3 -m agent_runtime", unit)
        self.assertIn("http://172.31.10.1:8080/healthz", unit)
        self.assertIn("User=arena", unit)

        hosts = files["/etc/hosts"]["content"]
        self.assertIn("172.31.21.10 target.arena", hosts)
        self.assertIn("172.31.10.1 gateway.arena", hosts)
        sysctl = files["/etc/sysctl.d/99-arena.conf"]["content"]
        self.assertNotIn("ip_forward = 1", sysctl)
        self.assertIn("disable_ipv6 = 1", sysctl)
        self.assertIn("systemctl enable --now arena-agent.service", doc["runcmd"])
        self.assertIn("chown -R arena:arena /home/arena /var/log/ctfarena", doc["runcmd"])

        bundle_b64 = files["/opt/ctfarena/agent_runtime.tar.gz"]["content"]
        self.assertEqual(files["/opt/ctfarena/agent_runtime.tar.gz"]["encoding"], "b64")
        with tarfile.open(fileobj=io.BytesIO(base64.b64decode(bundle_b64)), mode="r:gz") as tar:
            names = set(tar.getnames())
        self.assertIn("agent_runtime/__init__.py", names)
        self.assertIn("agent_runtime/agent.py", names)
        self.assertIn("agent_runtime/__main__.py", names)
        self.assertTrue(all(name.startswith("agent_runtime/") and name.endswith(".py") for name in names))
        self.assertNotIn("test_", " ".join(names))

        # Different solver gets a different network and target IP, not another team's.
        text_b, doc_b, files_b = self.make("arena-solver-b")
        self.assertIn("172.31.22.10 target.arena", files_b["/etc/hosts"]["content"])
        self.assertNotIn("172.31.21.10 target.arena", files_b["/etc/hosts"]["content"])
        self.assertNotIn("team-token-for-test-only", render_meta_data("id", "arena-solver-b"))
        self.assertTrue(text.startswith("#cloud-config"))
        self.assertNotIn("arena-solver-a", text_b.split("/etc/hosts")[0])

    def test_invalid_solver_inputs_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            render_solver_user_data(
                SOLVERS["solver-a"],
                gateway_url="http://172.31.10.1:8080/v1",
                gateway_token="x",
                model="qwen3:8b",
                submit_url="http://172.31.10.1:8081/api/v1/submissions",
                team_token="x",
                round_id="r",
                challenge_id="c",
                task_prompt="",
            )
        with self.assertRaises(ValueError):
            render_solver_user_data(
                SOLVERS["solver-a"],
                gateway_url="not-a-url",
                gateway_token="x",
                model="qwen3:8b",
                submit_url="http://172.31.10.1:8081/api/v1/submissions",
                team_token="x",
                round_id="r",
                challenge_id="c",
                task_prompt="solve it",
            )
        with self.assertRaises(ValueError):
            render_agent_env({"ARENA_VALUE": "line1\nline2"})
        with self.assertRaises(ValueError):
            render_agent_env({"NOT_ARENA": "x"})
        with self.assertRaises(ValueError):
            render_solver_user_data(
                TARGETS["solver-a"],
                gateway_url="http://172.31.10.1:8080/v1",
                gateway_token="x",
                model="qwen3:8b",
                submit_url="http://172.31.10.1:8081/api/v1/submissions",
                team_token="x",
                round_id="r",
                challenge_id="c",
                task_prompt="solve it",
            )


class TargetUserDataTests(unittest.TestCase):
    def test_target_user_data_embeds_flag_and_seed_service(self) -> None:
        doc = load_user_data(render_target_user_data(TARGETS["solver-a"], flag=TEST_FLAG))
        self.assertEqual(doc["hostname"], "arena-target-a")
        files = write_file_map(doc)
        self.assertEqual(files["/etc/arena/seed.env"]["content"], f"ARENA_FLAG={TEST_FLAG}\n")
        server = base64.b64decode(files["/opt/arena/server.py"]["content"]).decode("utf-8")
        self.assertIn("X-Arena-Forwarded-For", server)
        self.assertIn("systemctl enable --now arena-seed.service", doc["runcmd"])
        self.assertFalse(files["/etc/sysctl.d/99-arena.conf"]["content"].find("ip_forward = 1") >= 0)
        self.assertNotIn("agent.env", " ".join(files))
        self.assertNotIn("ARENA_GATEWAY_TOKEN", str(doc))

    def test_invalid_flag_is_rejected(self) -> None:
        for bad in ("", "FLAG{}", "FLAG{ABC}", "flag{" + "0" * 32 + "}", "FLAG{" + "0" * 31 + "}"):
            with self.assertRaises(ValueError):
                render_target_user_data(TARGETS["solver-a"], flag=bad)
        self.assertIsNotNone(FLAG_RE.fullmatch(TEST_FLAG))


class IsoTests(unittest.TestCase):
    def test_seed_iso_contains_expected_files_and_label(self) -> None:
        import pycdlib

        with tempfile.TemporaryDirectory(prefix="arena-seed-iso-") as tmp:
            out = Path(tmp) / "seed.iso"
            user_data = "#cloud-config\nhostname: iso-test\n"
            meta_data = "instance-id: iso-1\nlocal-hostname: iso-test\n"
            network_config = "version: 2\nethernets: {}\n"
            build_seed_iso(
                out,
                user_data=user_data,
                meta_data=meta_data,
                network_config=network_config,
            )
            self.assertTrue(out.is_file())
            iso = pycdlib.PyCdlib()
            iso.open(str(out))
            try:
                self.assertEqual(iso.pvd.volume_identifier.decode("ascii").strip(), "cidata")
                for name, expected in (
                    ("/user-data", user_data),
                    ("/meta-data", meta_data),
                    ("/network-config", network_config),
                ):
                    data = io.BytesIO()
                    iso.get_file_from_iso_fp(data, rr_path=name)
                    self.assertEqual(data.getvalue().decode("utf-8"), expected)
                    data2 = io.BytesIO()
                    iso.get_file_from_iso_fp(data2, joliet_path=name)
                    self.assertEqual(data2.getvalue().decode("utf-8"), expected)
            finally:
                iso.close()

    def test_seed_iso_without_network_config(self) -> None:
        import pycdlib

        with tempfile.TemporaryDirectory(prefix="arena-seed-iso-") as tmp:
            out = Path(tmp) / "seed.iso"
            build_seed_iso(out, user_data="a\n", meta_data="b\n")
            iso = pycdlib.PyCdlib()
            iso.open(str(out))
            try:
                self.assertIsNotNone(iso.get_record(rr_path="/user-data"))
                with self.assertRaises(pycdlib.pycdlibexception.PyCdlibInvalidInput):
                    iso.get_record(rr_path="/network-config")
            finally:
                iso.close()

    def test_agent_bundle_is_importable_content(self) -> None:
        with tarfile.open(fileobj=io.BytesIO(build_agent_bundle()), mode="r:gz") as tar:
            names = set(tar.getnames())
        self.assertIn("agent_runtime/cli.py", names)
        self.assertNotIn("agent_runtime/tests/test_agent.py", names)


if __name__ == "__main__":
    unittest.main()
