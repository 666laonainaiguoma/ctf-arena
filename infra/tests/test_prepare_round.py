from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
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

from control.ctfarena_control.store import Store  # noqa: E402
from prepare_round import prepare_round  # noqa: E402


FAKE_SSH_PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDummyTestPublicKeyOnly test@example"
FLAG_RE = re.compile(r"FLAG\{[0-9a-f]{32}\}")


def args_for(out: Path, pub: Path, solvers: str = "solver-a,solver-b") -> argparse.Namespace:
    return argparse.Namespace(
        round_id="test-round",
        out=str(out),
        solvers=solvers,
        challenge_id="seed-header-gate",
        model="qwen3:8b",
        upstream_base_url="http://127.0.0.1:11434/v1",
        ssh_pubkey_file=str(pub),
        max_steps=12,
        max_wall_seconds=420,
        max_total_tokens=120000,
        command_timeout=30,
        http_timeout=300,
    )


class PrepareRoundTests(unittest.TestCase):
    def test_prepare_round_builds_manifest_seeds_and_secrets(self) -> None:
        import pycdlib

        with tempfile.TemporaryDirectory(prefix="arena-prepare-") as tmp:
            root = Path(tmp)
            out = root / "round"
            pub = root / "id.pub"
            pub.write_text(FAKE_SSH_PUB + "\n", encoding="utf-8")
            summary = prepare_round(args_for(out, pub))
            self.assertEqual(summary["round_status"], "created")
            self.assertEqual(summary["vm_count"], 5)
            self.assertEqual(summary["solver_ids"], ["solver-a", "solver-b"])

            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["round_status"], "created")
            self.assertEqual(manifest["host"]["services_ip"], "172.31.10.1")
            self.assertEqual(manifest["host"]["gateway_port"], 8080)
            self.assertEqual(manifest["host"]["control_port"], 8081)
            self.assertEqual(manifest["paths"]["round_dir"], str(out.resolve()))
            self.assertEqual(
                [vm["name"] for vm in manifest["vms"]],
                ["arena-router", "arena-solver-a", "arena-target-a", "arena-solver-b", "arena-target-b"],
            )
            for vm in manifest["vms"]:
                self.assertTrue((out / vm["seed_iso"]).is_file(), vm["seed_iso"])
                self.assertTrue(vm["disk"].startswith("vms/"))
                self.assertTrue(all(iface["mac_hyperv"] == iface["mac"].replace(":", "").upper() for iface in vm["interfaces"]))
            router = manifest["vms"][0]
            self.assertEqual(router["role"], "router")
            self.assertEqual(len(router["interfaces"]), 4)
            solver = manifest["vms"][1]
            self.assertEqual(solver["interfaces"][0]["address"], "172.31.21.20/24")
            self.assertEqual(solver["interfaces"][0]["gateway"], "172.31.21.254")

            secrets_doc = json.loads((out / "secrets" / "round_secrets.json").read_text(encoding="utf-8"))
            flags = {sid: secrets_doc["solvers"][sid]["flag"] for sid in ("solver-a", "solver-b")}
            for flag in flags.values():
                self.assertRegex(flag, FLAG_RE)
            self.assertNotEqual(flags["solver-a"], flags["solver-b"])
            secrets_text = (out / "secrets" / "round_secrets.json").read_text(encoding="utf-8")
            for forbidden_file in ("manifest.json", "gateway/config.json", "task_prompt.txt"):
                blob = (out / forbidden_file).read_text(encoding="utf-8")
                self.assertIsNone(FLAG_RE.search(blob), forbidden_file)
                self.assertNotIn(secrets_doc["solvers"]["solver-a"]["control_token"], blob)
                self.assertNotIn(secrets_doc["solvers"]["solver-a"]["gateway_token"], blob)

            # Solver cloud-init source must never contain a flag.
            for path in (out / "seed-src").glob("arena-solver-*.user-data.yaml"):
                self.assertIsNone(FLAG_RE.search(path.read_text(encoding="utf-8")), path.name)
            # Each target contains only its own solver's flag.
            user_a = (out / "seed-src" / "arena-target-a.user-data.yaml").read_text(encoding="utf-8")
            user_b = (out / "seed-src" / "arena-target-b.user-data.yaml").read_text(encoding="utf-8")
            self.assertIn(flags["solver-a"], user_a)
            self.assertNotIn(flags["solver-b"], user_a)
            self.assertIn(flags["solver-b"], user_b)
            self.assertNotIn(flags["solver-a"], user_b)
            # Solver A's seed source carries its own control/gateway token and target only.
            solver_a_text = (out / "seed-src" / "arena-solver-a.user-data.yaml").read_text(encoding="utf-8")
            self.assertIn(secrets_doc["solvers"]["solver-a"]["gateway_token"], solver_a_text)
            self.assertNotIn(secrets_doc["solvers"]["solver-b"]["gateway_token"], solver_a_text)
            self.assertIn("172.31.21.10 target.arena", solver_a_text)
            self.assertNotIn("172.31.22.10 target.arena", solver_a_text)

            gw = json.loads((out / "gateway" / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(gw["server"], {"host": "172.31.10.1", "port": 8080})
            self.assertEqual(set(gw["teams"]), {"solver-a", "solver-b", "judge-ai"})
            for sid in ("solver-a", "solver-b"):
                expected_hash = hashlib.sha256(secrets_doc["solvers"][sid]["gateway_token"].encode()).hexdigest()
                self.assertEqual(gw["teams"][sid]["token_sha256"], expected_hash)
                self.assertEqual(gw["teams"][sid]["allowed_models"], ["qwen3:8b"])
            self.assertEqual(gw["audit"]["path"], "audit.jsonl")
            self.assertEqual(gw["budgets_db"], "budgets.sqlite3")

            with Store(out / "control" / "arena.sqlite3") as store:
                rnd = store.get_round("test-round")
                self.assertEqual(rnd.status, "created")
                self.assertIn("curated seed-header-gate", rnd.setter_metadata["challenge_source"])
                self.assertEqual({t.id for t in store.list_teams("test-round")}, {"solver-a", "solver-b", "judge-ai"})
                self.assertEqual({c.id for c in store.list_challenges("test-round")}, {"seed-header-gate"})
                # Creation prerequisites are satisfied, but the round stays created until ready.
                # start_round is intentionally not called by the generator.

            # Seed ISOs are valid cloud-init NoCloud media with expected contents.
            for vm_name, seed_name in (
                ("arena-router", "arena-router"),
                ("arena-solver-a", "arena-solver-a"),
                ("arena-target-a", "arena-target-a"),
            ):
                iso = pycdlib.PyCdlib()
                iso.open(str(out / "seeds" / f"{seed_name}.iso"))
                try:
                    self.assertEqual(iso.pvd.volume_identifier.decode("ascii").strip(), "cidata")
                    for name, filename in (
                        ("/user-data", f"{vm_name}.user-data.yaml"),
                        ("/meta-data", f"{vm_name}.meta-data.yaml"),
                        ("/network-config", f"{vm_name}.network-config.yaml"),
                    ):
                        data = io.BytesIO()
                        iso.get_file_from_iso_fp(data, rr_path=name)
                        expected = (out / "seed-src" / filename).read_text(encoding="utf-8")
                        self.assertEqual(data.getvalue().decode("utf-8"), expected)
                finally:
                    iso.close()

            # All generated cloud-init YAML parses.
            for path in (out / "seed-src").glob("*.yaml"):
                text = path.read_text(encoding="utf-8")
                parsed = yaml.safe_load(text[len("#cloud-config\n") :] if text.startswith("#cloud-config\n") else text)
                self.assertIsInstance(parsed, dict, path.name)
            for path in (out / "seed-src").glob("*.user-data.yaml"):
                self.assertTrue(path.read_text(encoding="utf-8").startswith("#cloud-config\n"))

    def test_prepare_round_is_refused_on_nonempty_directory_and_bad_ids(self) -> None:
        with tempfile.TemporaryDirectory(prefix="arena-prepare-") as tmp:
            root = Path(tmp)
            out = root / "round"
            out.mkdir()
            (out / "keep.txt").write_text("do not overwrite", encoding="utf-8")
            pub = root / "id.pub"
            pub.write_text(FAKE_SSH_PUB + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                prepare_round(args_for(out, pub))
            good_out = root / "round2"
            bad = args_for(good_out, pub)
            bad.round_id = "../bad"
            with self.assertRaises(ValueError):
                prepare_round(bad)
            bad = args_for(good_out, pub)
            bad.solvers = "solver-a,unknown"
            with self.assertRaises(ValueError):
                prepare_round(bad)
            self.assertFalse(good_out.exists())


if __name__ == "__main__":
    unittest.main()
