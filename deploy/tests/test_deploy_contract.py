"""Contract, dry-run and read-only tests for the CTF Arena deployment tooling.

The tests are layered so they can run on Linux developers' machines and on the
GitHub windows-latest runner without Hyper-V or cached assets:

* configuration / static / CI checks run everywhere;
* local-artifact hash checks run only when ``artifacts/`` exists;
* PowerShell behaviour checks need Windows PowerShell and are skipped elsewhere;
* no test runs a non-dry-run Host/Vms/All phase, starts a console, downloads
  assets, or modifies anything under ``artifacts/`` (reports go to temp dirs).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "deploy" / "deploy.config.json"
DEPLOY_SCRIPT = ROOT / "bootstrap" / "Deploy-CTFArena.ps1"
READINESS_SCRIPT = ROOT / "bootstrap" / "Check-Readiness.ps1"
ASSETS_SCRIPT = ROOT / "scripts" / "Get-CTFArenaAssets.ps1"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
DEPLOY_README = ROOT / "deploy" / "README.md"

IS_WINDOWS = os.name == "nt"
POWERSHELL = shutil.which("powershell") if IS_WINDOWS else None
HAS_WINDOWS_PS = bool(IS_WINDOWS and POWERSHELL)
PS_SKIP = "Windows PowerShell (5.1) is required for dynamic deployment checks"

CONSOLE_URL = "http://127.0.0.1:8765/api/health"
PHASES = ["Plan", "Preflight", "Host", "Assets", "Vms", "Console", "All"]
DEPLOY_PHASES = ["Preflight", "Host", "Assets", "Vms", "Console"]
SIX_SUITE_COMMANDS = [
    "python -m unittest discover -s control/tests -v",
    "python -m unittest discover -s gateway/tests -v",
    "python -m unittest discover -s agent_runtime/tests -v",
    "python -m unittest discover -s challenges/seed-header-gate/tests -v",
    "python -m unittest discover -s infra/tests -v",
    "python -m unittest discover -s arena_console/tests -v",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def manifest_hash(manifest_path: Path, image_name: str) -> str | None:
    for line in manifest_path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.match(r"^([0-9a-fA-F]{64})\s+[* ]?(.+?)\s*$", line)
        if match and match.group(2).strip() == image_name:
            return match.group(1).lower()
    return None


def run_powershell(script: Path, *args: str, timeout: int = 240) -> subprocess.CompletedProcess:
    if not HAS_WINDOWS_PS:
        raise unittest.SkipTest(PS_SKIP)
    command = [
        POWERSHELL,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        *[str(arg) for arg in args],
    ]
    return subprocess.run(
        command,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def parse_stdout_json(result: subprocess.CompletedProcess) -> dict:
    text = (result.stdout or "").lstrip("\ufeff").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:  # pragma: no cover - diagnostic path
        raise AssertionError(
            "stdout is not clean JSON: {0}\n--- stdout ---\n{1}\n--- stderr ---\n{2}".format(
                exc, text[:4000], (result.stderr or "")[:2000]
            )
        ) from None


def deploy_snapshot() -> list[tuple[str, int, int]] | None:
    directory = ROOT / "artifacts" / "deploy"
    if not directory.exists():
        return None
    # Only the top-level report directory is the orchestrator's contract surface.
    # Local scratch trees such as artifacts/deploy/_selftest and test logs must not
    # make the dry-run assertions flaky on the lab host.
    return sorted(
        (str(path.relative_to(directory)), path.stat().st_size, path.stat().st_mtime_ns)
        for path in directory.iterdir()
        if path.is_file()
    )


def console_health() -> dict | None:
    try:
        with urllib.request.urlopen(CONSOLE_URL, timeout=2) as response:
            body = response.read().decode("utf-8", errors="replace")
        return json.loads(body)
    except Exception:
        return None


def console_healthy() -> bool:
    health = console_health()
    return bool(
        health
        and health.get("status") == "ok"
        and health.get("service") == "ctf-arena-console"
    )


def local_assets_present() -> bool:
    config = load_config()
    assets = config["assets"]
    paths = [
        ROOT / assets["ubuntuCloudImage"]["path"],
        ROOT / assets["ubuntuCloudImage"]["sha256Sums"]["path"],
        ROOT / assets["qemuImg"]["archive"]["path"],
        ROOT / assets["qemuImg"]["extractDir"] / assets["qemuImg"]["executable"]["relativePath"],
        ROOT / assets["baseVhdx"]["path"],
    ]
    return all(path.exists() for path in paths)


# ---------------------------------------------------------------------------
# Configuration contract
# ---------------------------------------------------------------------------


class DeployConfigContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_config()

    def test_schema_and_top_level_sections(self) -> None:
        config = self.config
        self.assertEqual(config["schemaVersion"], 1)
        self.assertEqual(config["name"], "ctf-arena-deploy-config")
        self.assertEqual(config["retrievedAt"], "2027-01-01")
        for section in ("paths", "assets", "host", "network", "vm", "console", "round", "phases", "exitCodes"):
            self.assertIn(section, config)
        self.assertEqual(
            config["paths"],
            {
                "artifactsDir": "artifacts",
                "imagesDir": "artifacts/images",
                "toolsDir": "artifacts/tools",
                "deployDir": "artifacts/deploy",
                "roundsDir": "artifacts/rounds",
            },
        )

    def test_ubuntu_cloud_image_pin(self) -> None:
        cloud = self.config["assets"]["ubuntuCloudImage"]
        self.assertEqual(cloud["name"], "ubuntu-24.04-server-cloudimg-amd64.img")
        self.assertEqual(cloud["path"], "artifacts/images/ubuntu-24.04-server-cloudimg-amd64.img")
        self.assertEqual(cloud["channel"], "pinned")
        self.assertEqual(cloud["release"], "20261213")
        self.assertEqual(cloud["sizeBytes"], 607870464)
        self.assertEqual(
            cloud["sha256"],
            "ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2",
        )
        self.assertEqual(
            cloud["urls"],
            [
                "https://cloud-images.ubuntu.com/releases/noble/release-20261213/ubuntu-24.04-server-cloudimg-amd64.img",
                "https://mirrors.nju.edu.cn/ubuntu-cloud-images/releases/noble/release-20261213/ubuntu-24.04-server-cloudimg-amd64.img",
            ],
        )
        sums = cloud["sha256Sums"]
        self.assertEqual(sums["name"], "SHA256SUMS")
        self.assertEqual(sums["path"], "artifacts/images/SHA256SUMS")
        self.assertEqual(sums["sizeBytes"], 7843)
        self.assertEqual(
            sums["sha256"],
            "92a88f15c9b7356c5dc7bb4e5a6cbfcc8c0a990654cd68c671fb9804a7a7913d",
        )
        self.assertEqual(
            sums["urls"],
            [
                "https://cloud-images.ubuntu.com/releases/noble/release-20261213/SHA256SUMS",
                "https://mirrors.nju.edu.cn/ubuntu-cloud-images/releases/noble/release-20261213/SHA256SUMS",
            ],
        )
        self.assertIn("release-20261213", cloud["urls"][0])
        self.assertIn("release/", cloud["drift"]["currentChannelImageUrls"][0])
        self.assertNotIn("release-20261213", cloud["drift"]["currentChannelImageUrls"][0])
        self.assertEqual(cloud["drift"]["policy"], "pinned-release-url")

    def test_qemu_img_pin_and_file_hashes(self) -> None:
        qemu = self.config["assets"]["qemuImg"]
        self.assertEqual(qemu["version"], "2.3.0")
        self.assertEqual(qemu["platform"], "windows-x64")
        archive = qemu["archive"]
        self.assertEqual(archive["name"], "qemu-img-win-x64-2_3_0.zip")
        self.assertEqual(archive["path"], "artifacts/tools/qemu-img-win-x64-2_3_0.zip")
        self.assertEqual(archive["sizeBytes"], 3613527)
        self.assertEqual(
            archive["sha256"],
            "8dc1c69d9880919cdad8c09126a016262d4a9edf48b87a1ef587914fe4177909",
        )
        self.assertEqual(
            archive["urls"],
            ["https://cloudbase.it/downloads/qemu-img-win-x64-2_3_0.zip"],
        )
        self.assertEqual(archive["sourcePage"], "https://cloudbase.it/qemu-img-windows/")
        self.assertEqual(qemu["extractDir"], "artifacts/tools/qemu-img")
        executable = qemu["executable"]
        self.assertEqual(executable["relativePath"], "qemu-img.exe")
        self.assertEqual(
            executable["sha256"],
            "0021c72676a1b5b45713fdef612ae5cc82ee7281ee6bfb9f362403b0d6a042e0",
        )
        self.assertEqual(executable["sizeBytes"], 5615492)
        self.assertEqual(executable["versionPrefix"], "qemu-img version 2.3.0")
        files = {entry["name"]: entry for entry in qemu["requiredFiles"]}
        self.assertEqual(
            set(files),
            {
                "qemu-img.exe",
                "libgcc_s_sjlj-1.dll",
                "libglib-2.0-0.dll",
                "libgthread-2.0-0.dll",
                "libiconv-2.dll",
                "libintl-8.dll",
                "libssp-0.dll",
            },
        )
        self.assertEqual(files["qemu-img.exe"]["sha256"], executable["sha256"])
        for entry in qemu["requiredFiles"]:
            self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(entry["sizeBytes"], 0)

    def test_base_vhdx_contract(self) -> None:
        base = self.config["assets"]["baseVhdx"]
        self.assertEqual(base["path"], "artifacts/images/ubuntu-24.04-arena-base.vhdx")
        self.assertEqual(base["sourceImage"], "artifacts/images/ubuntu-24.04-server-cloudimg-amd64.img")
        self.assertEqual(base["virtualSize"], "8G")
        self.assertEqual(base["virtualSizeBytes"], 8 * 1024 * 1024 * 1024)
        self.assertEqual(base["minimumBytes"], 1024 * 1024 * 1024)
        self.assertEqual(base["sha256"], "")
        self.assertEqual(base["hashPolicy"], "optional")
        self.assertEqual(
            base["knownBuilds"][0]["sha256"],
            "0b544849b04d6aabcec0063019f577bb6f01fa6c97c9a4602a8562cc672283e4",
        )
        self.assertEqual(base["knownBuilds"][0]["sizeBytes"], 2155872256)

    def test_network_console_vm_and_round_defaults(self) -> None:
        network = self.config["network"]
        self.assertEqual(network["serviceSwitchName"], "Arena-Services")
        self.assertEqual(
            network["solverSwitchNames"],
            ["Arena-Solver-1", "Arena-Solver-2", "Arena-Solver-3"],
        )
        self.assertEqual(network["hostIp"], "172.31.10.1")
        self.assertEqual(network["prefixLength"], 24)
        self.assertEqual(network["servicePorts"], [8080, 8081])
        self.assertEqual(network["ollamaPort"], 11434)
        self.assertEqual(network["allowedRemote"], "172.31.10.0/24")
        console = self.config["console"]
        self.assertEqual(console["host"], "127.0.0.1")
        self.assertEqual(console["port"], 8765)
        self.assertEqual(console["healthPath"], "/api/health")
        self.assertEqual(console["serviceName"], "ctf-arena-console")
        self.assertEqual(console["module"], "arena_console")
        self.assertIn("python", console["pythonCandidates"])
        vm = self.config["vm"]
        self.assertEqual(vm["enableVirtualizationScript"], "bootstrap/Enable-Virtualization.ps1")
        self.assertEqual(vm["hostSetupScript"], "infra/Setup-LabHost.ps1")
        self.assertEqual(vm["newVmsScript"], "infra/New-ArenaVms.ps1")
        self.assertTrue(vm["neverDeleteOrRecreateExisting"])
        defaults = self.config["round"]["defaults"]
        self.assertEqual(defaults["solvers"], "solver-a,solver-b")
        self.assertEqual(defaults["model"], "qwen3:8b")
        self.assertEqual(defaults["difficulty"], "hard")
        self.assertEqual(defaults["sshPubkeyFile"], "artifacts/secrets/arena_ops_ed25519.pub")

    def test_phase_catalog_and_exit_codes(self) -> None:
        catalog = {entry["name"]: entry for entry in self.config["phases"]}
        self.assertEqual(list(catalog), PHASES)
        self.assertFalse(catalog["Plan"]["mutates"])
        self.assertTrue(catalog["Host"]["requiresAdmin"])
        self.assertTrue(catalog["Host"]["mayReboot"])
        self.assertTrue(catalog["Assets"]["mutates"])
        self.assertFalse(catalog["Assets"]["requiresAdmin"])
        self.assertTrue(catalog["Vms"]["mutates"])
        self.assertFalse(catalog["Vms"]["requiresAdmin"])
        self.assertTrue(catalog["Console"]["mutates"])
        self.assertFalse(catalog["Console"]["requiresAdmin"])
        self.assertEqual([entry["code"] for entry in self.config["exitCodes"]], [0, 1, 2])

    def test_asset_and_path_fields_are_relative_or_urls(self) -> None:
        config = self.config
        relative_fields = [
            config["paths"]["imagesDir"],
            config["paths"]["toolsDir"],
            config["paths"]["deployDir"],
            config["paths"]["roundsDir"],
            config["assets"]["ubuntuCloudImage"]["path"],
            config["assets"]["ubuntuCloudImage"]["sha256Sums"]["path"],
            config["assets"]["qemuImg"]["archive"]["path"],
            config["assets"]["qemuImg"]["extractDir"],
            config["assets"]["baseVhdx"]["path"],
            config["vm"]["enableVirtualizationScript"],
            config["vm"]["hostSetupScript"],
            config["vm"]["newVmsScript"],
            config["round"]["defaults"]["sshPubkeyFile"],
        ]
        for value in relative_fields:
            with self.subTest(value=value):
                self.assertFalse(Path(value).is_absolute(), value)
                self.assertNotRegex(value, r"^[A-Za-z]:")
                self.assertNotIn("..", Path(value).parts)
                self.assertNotIn("\\", value)

    def test_local_artifacts_match_config_and_manifest(self) -> None:
        if not local_assets_present():
            self.skipTest("local artifacts are not present (CI checkout); hash assertions run on the lab host")
        config = self.config
        cloud = config["assets"]["ubuntuCloudImage"]
        image = ROOT / cloud["path"]
        self.assertEqual(image.stat().st_size, cloud["sizeBytes"])
        self.assertEqual(sha256_file(image), cloud["sha256"])
        sums = ROOT / cloud["sha256Sums"]["path"]
        self.assertEqual(sums.stat().st_size, cloud["sha256Sums"]["sizeBytes"])
        self.assertEqual(sha256_file(sums), cloud["sha256Sums"]["sha256"])
        self.assertEqual(manifest_hash(sums, cloud["name"]), cloud["sha256"])
        archive = ROOT / config["assets"]["qemuImg"]["archive"]["path"]
        self.assertEqual(archive.stat().st_size, config["assets"]["qemuImg"]["archive"]["sizeBytes"])
        self.assertEqual(sha256_file(archive), config["assets"]["qemuImg"]["archive"]["sha256"])
        extract_dir = ROOT / config["assets"]["qemuImg"]["extractDir"]
        for entry in config["assets"]["qemuImg"]["requiredFiles"]:
            path = extract_dir / entry["name"]
            with self.subTest(file=entry["name"]):
                self.assertTrue(path.is_file(), path)
                self.assertEqual(path.stat().st_size, entry["sizeBytes"])
                self.assertEqual(sha256_file(path), entry["sha256"])
        base = ROOT / config["assets"]["baseVhdx"]["path"]
        self.assertTrue(base.is_file())
        self.assertGreaterEqual(base.stat().st_size, config["assets"]["baseVhdx"]["minimumBytes"])
        qemu = extract_dir / config["assets"]["qemuImg"]["executable"]["relativePath"]
        self.assertTrue(qemu.is_file())
        info = subprocess.run(
            [str(qemu), "info", str(base)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(info.returncode, 0, info.stderr)
        self.assertIn("file format: vhdx", info.stdout)
        size_match = re.search(r"virtual size:.*?\((\d+) bytes\)", info.stdout)
        self.assertIsNotNone(size_match, info.stdout)
        self.assertEqual(int(size_match.group(1)), config["assets"]["baseVhdx"]["virtualSizeBytes"])


# ---------------------------------------------------------------------------
# Static script / release hygiene contract
# ---------------------------------------------------------------------------


class ScriptStaticContractTests(unittest.TestCase):
    def test_deploy_phase_and_parameter_contract(self) -> None:
        text = DEPLOY_SCRIPT.read_text(encoding="utf-8")
        match = re.search(r"ValidateSet\(([^)]*)\)", text)
        self.assertIsNotNone(match)
        names = re.findall(r"'([A-Za-z]+)'", match.group(1))
        self.assertEqual(names, PHASES)
        for parameter in (
            "$Phase",
            "$DryRun",
            "$ConfigPath",
            "$RoundId",
            "$ReportPath",
            "$AllowReboot",
            "$PythonPath",
            "$Json",
        ):
            self.assertIn(parameter, text)
        for token in (
            "Enable-Virtualization.ps1",
            "Setup-LabHost.ps1",
            "New-ArenaVms.ps1",
            "Get-CTFArenaAssets.ps1",
            "/api/health",
            "AllowReboot",
            "never deleted or recreated",
        ):
            self.assertIn(token, text)

    def test_asset_parameter_contract(self) -> None:
        text = ASSETS_SCRIPT.read_text(encoding="utf-8")
        for token in (
            "$ConfigPath",
            "$VerifyOnly",
            "$Offline",
            "$Force",
            "$SkipHashUpdate",
            "$Json",
            "$ReportPath",
            ".part",
            "qemu-img convert",
            "SHA256SUMS",
            "SkipHashUpdate",
        ):
            self.assertIn(token, text)

    def test_readiness_hyperv_hard_wsl_optional_contract(self) -> None:
        text = READINESS_SCRIPT.read_text(encoding="utf-8")
        self.assertRegex(text, r"\[switch\]\s*\$RequireWsl")
        self.assertIn("labReady", text)
        self.assertIn("requireWsl", text)
        self.assertIn("fullyReady", text)
        self.assertIn("blockers", text)
        self.assertIn("warnings", text)
        self.assertNotIn("if ($hyperVReady -and $wslReady) { exit 0 } else { exit 2 }", text)

    def test_scripts_are_ascii_and_free_of_pwsh7_only_operators(self) -> None:
        for script in (DEPLOY_SCRIPT, READINESS_SCRIPT, ASSETS_SCRIPT):
            data = script.read_bytes()
            with self.subTest(script=script.name):
                self.assertTrue(all(byte < 128 for byte in data), "PowerShell 5.1 reads BOM-less files as ANSI; keep scripts ASCII")
                text = data.decode("ascii")
                self.assertNotIn("??", text)
                self.assertNotIn("&&", text)
                self.assertNotIn("||", text)
                self.assertNotIn("-Parallel", text)
                self.assertNotIn("ForEach-Object -Parallel", text)

    def test_new_files_pass_release_check_rules(self) -> None:
        sys.path.insert(0, str(ROOT / "scripts"))
        import release_check  # type: ignore

        files = [
            "deploy/deploy.config.json",
            "deploy/README.md",
            "deploy/tests/__init__.py",
            "deploy/tests/test_deploy_contract.py",
            "bootstrap/Deploy-CTFArena.ps1",
            "bootstrap/Check-Readiness.ps1",
            "scripts/Get-CTFArenaAssets.ps1",
            ".github/workflows/ci.yml",
        ]
        for relative in files:
            path = ROOT / relative
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            with self.subTest(file=relative):
                self.assertEqual(release_check._path_findings(relative, text), [])
                self.assertEqual(release_check._secret_findings(relative, text), [])
                self.assertEqual(release_check._evidence_findings(relative, text), [])

    def test_ci_workflow_contract(self) -> None:
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        for command in SIX_SUITE_COMMANDS:
            self.assertIn(command, text)
        self.assertNotIn("117 tests", text)
        self.assertNotIn("(117 tests)", text)
        self.assertIn("python -m unittest discover -s deploy/tests -v", text)
        self.assertIn("deploy", text)
        parser_line = next((line for line in text.splitlines() if "Get-ChildItem" in line), "")
        for directory in ("bootstrap", "infra", "scripts", "deploy"):
            self.assertIn(directory, parser_line)
        self.assertIn("Deploy-CTFArena.ps1", text)
        self.assertIn("-Phase Plan -Json", text)
        self.assertIn("-Phase Preflight -DryRun -Json", text)
        self.assertIn("shell: powershell", text)
        compile_line = next((line for line in text.splitlines() if "compileall" in line), "")
        self.assertIn("deploy", compile_line)


# ---------------------------------------------------------------------------
# Plan and Preflight behaviour
# ---------------------------------------------------------------------------


@unittest.skipUnless(HAS_WINDOWS_PS, PS_SKIP)
class DeployPlanAndPreflightTests(unittest.TestCase):
    def test_plan_json_is_clean_ordered_and_side_effect_free(self) -> None:
        before = deploy_snapshot()
        result = run_powershell(DEPLOY_SCRIPT, "-Phase", "Plan", "-Json", timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = parse_stdout_json(result)
        self.assertEqual(plan["phase"], "Plan")
        self.assertEqual(plan["status"], "planned")
        self.assertEqual(plan["exitCode"], 0)
        self.assertTrue(plan["dryRun"])
        self.assertIsNone(plan["reportPath"])
        ordered = plan["plan"]["orderedPhases"]
        self.assertEqual([entry["name"] for entry in ordered], DEPLOY_PHASES)
        self.assertEqual([entry["order"] for entry in ordered], [1, 2, 3, 4, 5])
        for entry in ordered:
            self.assertTrue(entry["commands"], entry["name"])
        self.assertGreaterEqual(len(plan["plan"]["commands"]), len(DEPLOY_PHASES))
        self.assertTrue(plan["plan"]["prerequisites"])
        self.assertTrue(plan["nextSteps"])
        host = next(entry for entry in ordered if entry["name"] == "Host")
        self.assertTrue(host["requiresAdmin"])
        self.assertTrue(host["mayReboot"])
        # No absolute machine paths in the plan commands.
        for command in plan["plan"]["commands"]:
            self.assertNotRegex(command["command"], r"(?<![A-Za-z0-9])[A-Za-z]:\\")
        self.assertEqual(deploy_snapshot(), before, "Plan must not write any file")

    def test_preflight_dry_run_json_and_exit_code_contract(self) -> None:
        before = deploy_snapshot()
        result = run_powershell(DEPLOY_SCRIPT, "-Phase", "Preflight", "-DryRun", "-Json")
        self.assertIn(result.returncode, (0, 2), result.stderr)
        doc = parse_stdout_json(result)
        self.assertEqual(doc["phase"], "Preflight")
        self.assertTrue(doc["dryRun"])
        self.assertEqual(doc["exitCode"], result.returncode)
        self.assertIsNone(doc["reportPath"])
        self.assertEqual(doc["status"], "ok" if result.returncode == 0 else "blocked")
        if result.returncode == 0:
            self.assertEqual(doc["blockers"], [])
        else:
            self.assertTrue(doc["blockers"], "exit code 2 requires at least one blocker")
        checks = {entry["name"]: entry for entry in doc["checks"]}
        for name in (
            "os",
            "powershell",
            "admin",
            "hyperv",
            "virtualization",
            "rebootPending",
            "memory",
            "disk",
            "python",
            "node",
            "consolePort",
            "assets",
            "sshKey",
        ):
            self.assertIn(name, checks, "missing Preflight check: " + name)
        for check in doc["checks"]:
            self.assertIn(check["status"], {"pass", "warn", "fail", "info"})
            self.assertIn(check["severity"], {"pass", "info", "warning", "manual", "blocker"})
        self.assertEqual(deploy_snapshot(), before, "Preflight -DryRun must not write a report")

    def test_preflight_non_dry_run_writes_report(self) -> None:
        before = deploy_snapshot()
        with tempfile.TemporaryDirectory() as temp_dir:
            report_path = Path(temp_dir) / "preflight.json"
            result = run_powershell(
                DEPLOY_SCRIPT,
                "-Phase",
                "Preflight",
                "-Json",
                "-ReportPath",
                str(report_path),
            )
            self.assertIn(result.returncode, (0, 2), result.stderr)
            doc = parse_stdout_json(result)
            self.assertEqual(doc["phase"], "Preflight")
            self.assertFalse(doc["dryRun"])
            self.assertTrue(report_path.is_file(), "Preflight report was not written")
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["phase"], "Preflight")
            self.assertEqual(saved["status"], doc["status"])
            self.assertEqual(saved["exitCode"], result.returncode)
            self.assertTrue(saved["checks"])
            self.assertEqual(Path(saved["reportPath"]).resolve(), report_path.resolve())
        self.assertEqual(deploy_snapshot(), before, "explicit -ReportPath must not create artifacts/deploy files")


# ---------------------------------------------------------------------------
# Dry-run phase behaviour
# ---------------------------------------------------------------------------


@unittest.skipUnless(HAS_WINDOWS_PS, PS_SKIP)
class DeployDryRunPhaseTests(unittest.TestCase):
    def test_assets_dry_run_is_non_mutating(self) -> None:
        config = load_config()
        watched = [
            ROOT / config["assets"]["ubuntuCloudImage"]["path"],
            ROOT / config["assets"]["baseVhdx"]["path"],
        ]
        before_deploy = deploy_snapshot()
        before_watched = [path.stat().st_mtime_ns for path in watched if path.exists()]
        result = run_powershell(DEPLOY_SCRIPT, "-Phase", "Assets", "-DryRun", "-Json")
        self.assertEqual(result.returncode, 0, result.stderr)
        doc = parse_stdout_json(result)
        self.assertEqual(doc["phase"], "Assets")
        self.assertTrue(doc["dryRun"])
        self.assertEqual(doc["status"], "planned")
        self.assertIsNone(doc["reportPath"])
        self.assertEqual(doc["phases"]["Assets"]["status"], "planned")
        after_watched = [path.stat().st_mtime_ns for path in watched if path.exists()]
        self.assertEqual(after_watched, before_watched)
        self.assertEqual(deploy_snapshot(), before_deploy)

    def test_host_dry_run_is_safe(self) -> None:
        before = deploy_snapshot()
        result = run_powershell(DEPLOY_SCRIPT, "-Phase", "Host", "-DryRun", "-Json")
        self.assertEqual(result.returncode, 0, result.stderr)
        doc = parse_stdout_json(result)
        self.assertEqual(doc["phase"], "Host")
        self.assertTrue(doc["dryRun"])
        self.assertEqual(doc["status"], "planned")
        self.assertIsNone(doc["reportPath"])
        host_phase = doc["phases"]["Host"]
        self.assertIn(host_phase["status"], {"alreadyConfigured", "wouldRun"})
        self.assertEqual(deploy_snapshot(), before)

    def test_vms_dry_run_is_safe_and_reports_missing_round(self) -> None:
        before = deploy_snapshot()
        result = run_powershell(DEPLOY_SCRIPT, "-Phase", "Vms", "-DryRun", "-Json")
        self.assertEqual(result.returncode, 0, result.stderr)
        doc = parse_stdout_json(result)
        self.assertEqual(doc["phase"], "Vms")
        self.assertTrue(doc["dryRun"])
        self.assertEqual(doc["status"], "planned")
        self.assertIsNone(doc["reportPath"])
        vms_phase = doc["phases"]["Vms"]
        self.assertIn(vms_phase["status"], {"needsRound", "allVmsExist", "planned"})
        if vms_phase["status"] == "needsRound":
            self.assertTrue(vms_phase["needsRound"])
        self.assertEqual(deploy_snapshot(), before)

    def test_console_dry_run_detects_state_without_starting(self) -> None:
        healthy_before = console_healthy()
        before = deploy_snapshot()
        result = run_powershell(DEPLOY_SCRIPT, "-Phase", "Console", "-DryRun", "-Json")
        if result.returncode == 2 and '"portConflict"' in (result.stdout or "") and not healthy_before:
            self.skipTest("TCP 8765 is occupied by a non-console service in this environment")
        self.assertEqual(result.returncode, 0, result.stderr)
        doc = parse_stdout_json(result)
        self.assertEqual(doc["phase"], "Console")
        self.assertTrue(doc["dryRun"])
        self.assertEqual(doc["status"], "planned")
        self.assertIsNone(doc["reportPath"])
        console_phase = doc["phases"]["Console"]
        self.assertIn(console_phase["action"], {"alreadyRunning", "wouldStart"})
        if healthy_before:
            self.assertEqual(console_phase["action"], "alreadyRunning")
            self.assertIsNotNone(console_phase["pid"])
        else:
            self.assertEqual(console_phase["action"], "wouldStart")
            self.assertFalse(console_healthy(), "Console -DryRun must not start the console")
        self.assertEqual(console_healthy(), healthy_before)
        self.assertEqual(deploy_snapshot(), before)

    def test_all_dry_run_is_planned(self) -> None:
        before = deploy_snapshot()
        result = run_powershell(DEPLOY_SCRIPT, "-Phase", "All", "-DryRun", "-Json")
        self.assertEqual(result.returncode, 0, result.stderr)
        doc = parse_stdout_json(result)
        self.assertEqual(doc["phase"], "All")
        self.assertTrue(doc["dryRun"])
        self.assertEqual(doc["status"], "planned")
        self.assertIsNone(doc["reportPath"])
        for name in DEPLOY_PHASES:
            self.assertIn(name, doc["phases"], "All -DryRun must describe the {0} phase".format(name))
        self.assertEqual(doc["phases"]["Assets"]["status"], "planned")
        self.assertEqual(deploy_snapshot(), before, "All -DryRun must not write a report")

    def test_console_phase_skips_an_existing_healthy_console(self) -> None:
        if not console_healthy():
            self.skipTest("no console is listening on 127.0.0.1:8765; the start path is deliberately not exercised in tests")
        before = deploy_snapshot()
        with tempfile.TemporaryDirectory() as temp_dir:
            report_path = Path(temp_dir) / "console.json"
            result = run_powershell(
                DEPLOY_SCRIPT,
                "-Phase",
                "Console",
                "-Json",
                "-ReportPath",
                str(report_path),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            doc = parse_stdout_json(result)
            self.assertEqual(doc["phase"], "Console")
            self.assertFalse(doc["dryRun"])
            self.assertEqual(doc["status"], "ok")
            self.assertEqual(doc["phases"]["Console"]["action"], "alreadyRunning")
            self.assertIsNotNone(doc["phases"]["Console"]["pid"])
            self.assertTrue(report_path.is_file())
        self.assertTrue(console_healthy(), "the existing console must stay healthy")
        self.assertEqual(deploy_snapshot(), before)


# ---------------------------------------------------------------------------
# Asset script
# ---------------------------------------------------------------------------


@unittest.skipUnless(HAS_WINDOWS_PS, PS_SKIP)
class AssetScriptTests(unittest.TestCase):
    def test_verify_only_accepts_existing_assets_without_writing(self) -> None:
        if not local_assets_present():
            self.skipTest("local artifacts are not present (CI checkout)")
        config = load_config()
        before = deploy_snapshot()
        result = run_powershell(ASSETS_SCRIPT, "-VerifyOnly", "-Offline", "-Json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        doc = parse_stdout_json(result)
        self.assertEqual(doc["mode"], "verifyOnly")
        self.assertTrue(doc["offline"])
        self.assertEqual(doc["status"], "ok")
        self.assertEqual(doc["exitCode"], 0)
        self.assertIsNone(doc["reportPath"])
        assets = doc["assets"]
        self.assertEqual(assets["cloudImage"]["actualSha256"], config["assets"]["ubuntuCloudImage"]["sha256"])
        self.assertTrue(assets["cloudImage"]["matchesPinned"])
        self.assertTrue(assets["sha256Sums"]["ok"])
        self.assertTrue(assets["baseVhdx"]["ok"])
        self.assertEqual(assets["baseVhdx"]["format"], "vhdx")
        self.assertEqual(assets["baseVhdx"]["virtualSizeBytes"], config["assets"]["baseVhdx"]["virtualSizeBytes"])
        self.assertTrue(assets["qemuExecutable"]["executable"]["versionOk"])
        self.assertEqual(doc["failures"], [])
        self.assertEqual(deploy_snapshot(), before)

    def test_verify_only_missing_assets_fails_gracefully_without_creating_directories(self) -> None:
        config = load_config()
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            missing = temp_root / "missing"
            adjusted = json.loads(json.dumps(config))
            assets = adjusted["assets"]
            assets["ubuntuCloudImage"]["path"] = str(missing / "ubuntu.img")
            assets["ubuntuCloudImage"]["sha256Sums"]["path"] = str(missing / "SHA256SUMS")
            assets["qemuImg"]["archive"]["path"] = str(missing / "qemu.zip")
            assets["qemuImg"]["extractDir"] = str(missing / "tools" / "qemu-img")
            assets["baseVhdx"]["path"] = str(missing / "base.vhdx")
            config_path = temp_root / "config.json"
            config_path.write_text(json.dumps(adjusted, indent=2) + "\n", encoding="utf-8")
            result = run_powershell(
                ASSETS_SCRIPT,
                "-VerifyOnly",
                "-Offline",
                "-Json",
                "-ConfigPath",
                str(config_path),
            )
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            doc = parse_stdout_json(result)
            self.assertEqual(doc["mode"], "verifyOnly")
            self.assertEqual(doc["status"], "failed")
            self.assertEqual(doc["exitCode"], 2)
            self.assertTrue(doc["failures"])
            self.assertFalse(missing.exists(), "VerifyOnly must not create asset directories")
            self.assertEqual(sorted(path.name for path in temp_root.iterdir()), ["config.json"])

    def test_tampered_manifest_is_reported_without_overwriting(self) -> None:
        if not local_assets_present():
            self.skipTest("local artifacts are not present (CI checkout)")
        config = load_config()
        with tempfile.TemporaryDirectory() as temp_dir:
            adjusted = json.loads(json.dumps(config))
            adjusted["assets"]["ubuntuCloudImage"]["sha256"] = "0" * 64
            config_path = Path(temp_dir) / "tampered-config.json"
            config_path.write_text(json.dumps(adjusted, indent=2) + "\n", encoding="utf-8")
            image = ROOT / config["assets"]["ubuntuCloudImage"]["path"]
            before_mtime = image.stat().st_mtime_ns
            result = run_powershell(
                ASSETS_SCRIPT,
                "-VerifyOnly",
                "-Offline",
                "-Json",
                "-ConfigPath",
                str(config_path),
            )
            self.assertEqual(result.returncode, 2)
            doc = parse_stdout_json(result)
            self.assertEqual(doc["status"], "failed")
            self.assertTrue(any("drift" in failure.lower() for failure in doc["failures"]))
            self.assertEqual(image.stat().st_mtime_ns, before_mtime, "VerifyOnly must not modify the image")
            # -SkipHashUpdate explicitly trusts the same-origin manifest and records the drift.
            result2 = run_powershell(
                ASSETS_SCRIPT,
                "-VerifyOnly",
                "-Offline",
                "-Json",
                "-SkipHashUpdate",
                "-ConfigPath",
                str(config_path),
            )
            self.assertEqual(result2.returncode, 0, result2.stdout + result2.stderr)
            doc2 = parse_stdout_json(result2)
            self.assertEqual(doc2["status"], "ok")
            self.assertTrue(doc2["drift"]["detected"])
            self.assertTrue(doc2["warnings"])


# ---------------------------------------------------------------------------
# Check-Readiness
# ---------------------------------------------------------------------------


@unittest.skipUnless(HAS_WINDOWS_PS, PS_SKIP)
class ReadinessContractTests(unittest.TestCase):
    def test_hyperv_hard_wsl_optional_and_require_wsl(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report = Path(temp_dir) / "readiness.json"
            result = run_powershell(READINESS_SCRIPT, "-OutputPath", str(report), timeout=300)
            self.assertIn(result.returncode, (0, 2), result.stderr)
            self.assertTrue(report.is_file())
            doc = json.loads(report.read_text(encoding="utf-8-sig"))
            ready = doc["ready"]
            self.assertIsInstance(ready["hyperV"], bool)
            self.assertIsInstance(ready["wsl"], bool)
            self.assertEqual(doc["labReady"], ready["labReady"])
            self.assertEqual(ready["labReady"], ready["hyperV"])
            self.assertEqual(ready["fullyReady"], ready["hyperV"] and ready["wsl"])
            self.assertFalse(doc["requireWsl"])
            self.assertFalse(ready["requireWsl"])
            self.assertEqual(ready["ok"], ready["labReady"])
            self.assertEqual(result.returncode, 0 if ready["ok"] else 2)
            self.assertIsInstance(doc["ready"]["blockers"], list)
            self.assertIsInstance(doc["ready"]["warnings"], list)
            if not ready["hyperV"]:
                self.assertTrue(ready["blockers"])
                self.assertEqual(result.returncode, 2)

            report2 = Path(temp_dir) / "readiness-requirewsl.json"
            result2 = run_powershell(
                READINESS_SCRIPT,
                "-RequireWsl",
                "-OutputPath",
                str(report2),
                timeout=300,
            )
            self.assertIn(result2.returncode, (0, 2), result2.stderr)
            self.assertTrue(report2.is_file())
            doc2 = json.loads(report2.read_text(encoding="utf-8-sig"))
            ready2 = doc2["ready"]
            self.assertTrue(doc2["requireWsl"])
            self.assertTrue(ready2["requireWsl"])
            self.assertEqual(ready2["ok"], ready2["labReady"] and ready2["wsl"])
            self.assertEqual(result2.returncode, 0 if ready2["ok"] else 2)
            if not ready2["wsl"]:
                self.assertEqual(result2.returncode, 2)
                self.assertTrue(any("WSL" in item for item in ready2["blockers"]))
            else:
                self.assertEqual(result2.returncode, 0 if ready2["labReady"] else 2)


if __name__ == "__main__":
    unittest.main()
