#!/usr/bin/env python3
"""Release gate for the CTF Arena repository.

Checks the *tracked* content of this git repository (run after ``git add``):

1. No runtime/secret/ignored paths are tracked (``artifacts/``, ``.venv/``,
   caches, keys, databases, VM/disk images, seed ISOs, logs, env files).
2. ``.gitignore`` still ignores the sensitive runtime directories and does not
   ignore source directories.
3. No real secrets are present: flags, cloud API keys, private keys, bearer
   tokens, ``token_sha256`` literals, or real values copied from the local
   ``artifacts/`` directory into tracked files.
4. No machine-specific absolute paths (drive-letter user/data paths) occur in
   tracked files.
5. Every relative Markdown link resolves to a file (or directory) that is
   tracked by git, so public docs never link into gitignored ``artifacts/``.
6. The mirrored evidence under ``docs/evidence/round*/`` contains no flag,
   ``token_sha256``, 64-hex digest, bearer token, API key, or private key.

The script is stdlib-only and prints no secret values. Exit codes:
0 = clean, 1 = findings, 2 = could not run (for example, not a git checkout).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_DIR_PARTS = {
    "artifacts",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    "keys",
}
FORBIDDEN_NAMES = {
    ".env",
    "api_profiles.json",
    "round_secrets.json",
    "host_admin_token.txt",
}
FORBIDDEN_SUFFIXES = {
    ".pyc",
    ".pyo",
    ".pyd",
    ".log",
    ".vhdx",
    ".vhd",
    ".vmdk",
    ".iso",
    ".qcow2",
    ".img",
    ".pem",
    ".key",
    ".ppk",
}
FORBIDDEN_SQLITE_SUFFIXES = (".sqlite3", ".sqlite3-shm", ".sqlite3-wal", ".sqlite3-journal")

IGNORED_PROBES = (
    "artifacts/probe.txt",
    ".venv/probe.txt",
    "keys/probe.txt",
    "arena-ai-probe/file.txt",
    "arena-prepare-probe/file.txt",
    "arena-iso-test-probe/file.txt",
)
NOT_IGNORED_PROBES = (
    "README.md",
    "control/__init__.py",
    "control/tests/test_api.py",
    "gateway/app.py",
    "agent_runtime/agent.py",
    "challenges/seed-header-gate/server.py",
    "infra/cloudinit.py",
    "infra/tests/test_infra.py",
    "arena_console/app.py",
    "scripts/local_demo.py",
    "docs/runbook.md",
    "docs/evidence/README.md",
)

# --- Secret patterns -------------------------------------------------------
# The dummy flags below are used by unit tests and docs; real flags are random.
ALLOWED_DUMMY_FLAGS = {
    "FLAG{" + "0123456789abcdef" * 2 + "}",
}
FLAG_RE = re.compile(r"FLAG\{[0-9a-fA-F]{32,}\}")
BEARER_RE = re.compile(r"\bBearer\s+([A-Za-z0-9._~+/=-]{20,})")
TOKEN_HASH_RE = re.compile(r"token_sha256[\"']?\s*[:=]\s*[\"']?([0-9a-fA-F]{64})")
HEX64_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")
PRIVATE_KEY_RE = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")
API_KEY_PATTERNS = (
    ("sk- prefix", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("GitHub token", re.compile(r"\bghp_[A-Za-z0-9]{30,}\b")),
    ("GitHub token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
)

# --- Machine-specific path patterns ---------------------------------------
DRIVE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]:\\+[A-Za-z0-9_.\- ]+\\+[A-Za-z0-9_.\- ]+"
)
DRIVE_SLASH_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]:/[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+"
)
MAC_HOME_RE = re.compile(r"(?<![A-Za-z0-9_.-])/Users/[A-Za-z0-9_.\-]+/")

MARKDOWN_LINK_RE = re.compile(
    r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)"
)
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")


def _run_git(*args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(ROOT), *args],
        capture_output=True,
        check=False,
    )


def _tracked_files() -> list[str]:
    result = _run_git("ls-files", "-z")
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git ls-files failed: {message or 'not a git checkout'}")
    return [entry for entry in result.stdout.decode("utf-8").split("\0") if entry]


def _read_text(relative_path: str) -> str | None:
    path = ROOT / relative_path
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def _is_forbidden_tracked(path: str) -> str | None:
    parts = path.split("/")
    name = parts[-1]
    lower = name.lower()
    for part in parts[:-1]:
        if part in FORBIDDEN_DIR_PARTS:
            return f"forbidden tracked directory component {part!r}"
    if name in FORBIDDEN_NAMES:
        return f"forbidden tracked file name {name!r}"
    if lower.startswith(".env.") and lower != ".env.example":
        return "tracked environment file"
    if lower.startswith("api_key") and lower.endswith(".txt"):
        return "tracked API key text file"
    if "host_admin_token" in lower and lower.endswith(".txt"):
        return "tracked admin token file"
    if lower.endswith(FORBIDDEN_SQLITE_SUFFIXES):
        return "tracked SQLite database"
    if Path(name).suffix.lower() in FORBIDDEN_SUFFIXES:
        return f"tracked forbidden file type {Path(name).suffix.lower()!r}"
    return None


def _uniform(value: str) -> bool:
    return len(set(value.lower())) == 1


def _registry_path(text: str, start: int, matched: str) -> bool:
    """Return True for PowerShell registry paths such as HKLM:\\SOFTWARE\\..."""
    before = text[max(0, start - 3) : start].upper()
    if before in {"HKL", "HKC"}:
        return True
    return before.endswith("HK") and matched[:1].upper() == "U"


def _secret_findings(path: str, text: str) -> list[tuple[str, str]]:
    findings: list[tuple[str, str]] = []
    lines = text.splitlines()
    for line_no, line in enumerate(lines, 1):
        for match in FLAG_RE.finditer(line):
            literal = match.group(0)
            body = literal[5:-1]
            if literal in ALLOWED_DUMMY_FLAGS or _uniform(body):
                continue
            findings.append(("real-flag", f"{path}:{line_no} contains a literal 32-hex flag"))
        for match in BEARER_RE.finditer(line):
            findings.append(("bearer-token", f"{path}:{line_no} contains a long Bearer credential"))
        for match in TOKEN_HASH_RE.finditer(line):
            digest = match.group(1)
            if not _uniform(digest):
                findings.append(("token-hash", f"{path}:{line_no} contains a token_sha256 digest"))
        if PRIVATE_KEY_RE.search(line):
            findings.append(("private-key", f"{path}:{line_no} contains a private-key header"))
        for label, pattern in API_KEY_PATTERNS:
            if pattern.search(line):
                findings.append(("api-key", f"{path}:{line_no} contains a {label} shaped value"))
    return findings


def _evidence_findings(path: str, text: str) -> list[tuple[str, str]]:
    """Stricter checks for the copied, sanitized evidence excerpts."""
    parts = path.split("/")
    if len(parts) < 4 or parts[0] != "docs" or parts[1] != "evidence" or not parts[2].startswith("round"):
        return []
    findings: list[tuple[str, str]] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if "token_sha256" in line.lower():
            findings.append(("evidence-token-hash", f"{path}:{line_no} mentions token_sha256"))
        for match in HEX64_RE.finditer(line):
            findings.append(
                ("evidence-hex64", f"{path}:{line_no} contains a 64-hex digest")
            )
    return findings


def _path_findings(path: str, text: str) -> list[tuple[str, str]]:
    findings: list[tuple[str, str]] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        for match in DRIVE_PATH_RE.finditer(line):
            if _registry_path(line, match.start(), match.group(0)):
                continue
            findings.append(
                ("personal-path", f"{path}:{line_no} contains a machine-specific drive path")
            )
        if DRIVE_SLASH_PATH_RE.search(line):
            findings.append(
                ("personal-path", f"{path}:{line_no} contains a machine-specific drive path")
            )
        if MAC_HOME_RE.search(line):
            findings.append(
                ("personal-path", f"{path}:{line_no} contains a personal user home path")
            )
    return findings


def _strip_code(text: str) -> str:
    """Blank fenced code blocks and inline code while preserving line numbers."""
    out: list[str] = []
    in_fence = False
    fence = ""
    for line in text.splitlines():
        stripped = line.lstrip()
        if not in_fence and (stripped.startswith("```") or stripped.startswith("~~~")):
            in_fence = True
            fence = stripped[:3]
            out.append("")
            continue
        if in_fence:
            if stripped.startswith(fence):
                in_fence = False
            out.append("")
            continue
        out.append(INLINE_CODE_RE.sub("", line))
    return "\n".join(out)


def _link_findings(
    markdown_path: str, text: str, tracked: set[str]
) -> tuple[list[tuple[str, str]], int]:
    findings: list[tuple[str, str]] = []
    checked = 0
    base = (ROOT / markdown_path).parent
    for line_no, line in enumerate(_strip_code(text).splitlines(), 1):
        for match in MARKDOWN_LINK_RE.finditer(line):
            target = match.group(1).strip().strip("<>")
            if not target or target.startswith("#"):
                continue
            if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target):
                continue  # external URL or scheme
            relative = target.split("#", 1)[0].split("?", 1)[0]
            if not relative:
                continue
            checked += 1
            decoded = urllib.parse.unquote(relative)
            if decoded.startswith("/"):
                candidate = (ROOT / decoded.lstrip("/")).resolve()
            else:
                candidate = (base / decoded).resolve()
            try:
                repo_relative = candidate.relative_to(ROOT).as_posix()
            except ValueError:
                findings.append(
                    ("broken-link", f"{markdown_path}:{line_no} links outside the repository")
                )
                continue
            if candidate.is_file():
                if repo_relative not in tracked:
                    findings.append(
                        (
                            "untracked-link",
                            f"{markdown_path}:{line_no} links to an untracked file: {decoded}",
                        )
                    )
            elif candidate.is_dir():
                prefix = "" if repo_relative == "." else repo_relative.rstrip("/") + "/"
                if not any(entry.startswith(prefix) for entry in tracked):
                    findings.append(
                        (
                            "untracked-link",
                            f"{markdown_path}:{line_no} links to an untracked directory: {decoded}",
                        )
                    )
            else:
                findings.append(
                    ("broken-link", f"{markdown_path}:{line_no} target not found: {decoded}")
                )
    return findings, checked


def _load_local_secrets() -> tuple[list[tuple[str, str]], bool]:
    """Load real local secret values for a cross-check; never print or copy them."""
    values: list[tuple[str, str]] = []
    artifacts = ROOT / "artifacts"
    if not artifacts.is_dir():
        return values, False

    keys_dir = artifacts / "console" / "keys"
    if keys_dir.is_dir():
        for path in sorted(keys_dir.glob("*.txt")):
            try:
                value = path.read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if len(value) >= 16:
                values.append((f"artifacts/console/keys/{path.name}", value))

    rounds_dir = artifacts / "rounds"
    if rounds_dir.is_dir():
        for path in sorted(rounds_dir.glob("*/secrets/round_secrets.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            round_name = path.parent.parent.name

            def walk(node: object, key_hint: str) -> None:
                if isinstance(node, dict):
                    for key, value in node.items():
                        walk(value, str(key).lower())
                elif isinstance(node, list):
                    for value in node:
                        walk(value, key_hint)
                elif isinstance(node, str):
                    if len(node) >= 16 and any(
                        token in key_hint
                        for token in ("token", "flag", "secret", "key", "password")
                    ):
                        values.append((f"artifacts/rounds/{round_name}/secrets", node))

            walk(payload, "")

    private_key = artifacts / "secrets" / "arena_ops_ed25519"
    if private_key.is_file():
        try:
            value = private_key.read_text(encoding="utf-8").strip()
        except OSError:
            value = ""
        if len(value) >= 32:
            values.append(("artifacts/secrets/arena_ops_ed25519", value))

    # De-duplicate while keeping a stable order.
    seen: set[str] = set()
    unique: list[tuple[str, str]] = []
    for label, value in values:
        if value not in seen:
            seen.add(value)
            unique.append((label, value))
    return unique, True


def main() -> int:
    print("CTF Arena release check")
    print(f"repo: {ROOT}")

    try:
        tracked = _tracked_files()
    except FileNotFoundError:
        print("FAILED: git executable not found; this check needs a git checkout.")
        return 2
    except RuntimeError as exc:
        print(f"FAILED: {exc}")
        return 2

    tracked_set = set(tracked)
    print(f"tracked files: {len(tracked)}")

    findings: list[tuple[str, str]] = []

    # 1) Tracked path hygiene.
    for path in tracked:
        problem = _is_forbidden_tracked(path)
        if problem:
            findings.append(("tracked-path", f"{path}: {problem}"))

    # 2) .gitignore probes.
    for probe in IGNORED_PROBES:
        result = _run_git("check-ignore", "-q", "--no-index", "--", probe)
        if result.returncode != 0:
            findings.append(
                ("gitignore", f"{probe}: expected to be ignored but is not")
            )
    for probe in NOT_IGNORED_PROBES:
        result = _run_git("check-ignore", "-q", "--no-index", "--", probe)
        if result.returncode == 0:
            findings.append(
                ("gitignore", f"{probe}: source path unexpectedly ignored")
            )

    # 3) Secret scan, evidence scan, personal path scan.
    text_files: list[tuple[str, str]] = []
    for path in tracked:
        text = _read_text(path)
        if text is not None:
            text_files.append((path, text))

    for path, text in text_files:
        findings.extend(_secret_findings(path, text))
        findings.extend(_evidence_findings(path, text))
        findings.extend(_path_findings(path, text))

    # 4) Cross-check tracked text against real values in local artifacts/.
    local_secrets, artifacts_present = _load_local_secrets()
    local_checked = 0
    if local_secrets:
        for path, text in text_files:
            for label, value in local_secrets:
                index = text.find(value)
                if index >= 0:
                    line_no = text.count("\n", 0, index) + 1
                    findings.append(
                        (
                            "local-secret-copy",
                            f"{path}:{line_no} contains a real secret value from {label} "
                            "(value not printed)",
                        )
                    )
        local_checked = len(local_secrets)

    # 5) Markdown relative links must point to tracked content.
    links_checked = 0
    for path, text in text_files:
        if not path.lower().endswith(".md"):
            continue
        link_findings, count = _link_findings(path, text, tracked_set)
        links_checked += count
        findings.extend(link_findings)

    if findings:
        print()
        print(f"FAILED: {len(findings)} finding(s)")
        for rule, message in findings:
            print(f"  [{rule}] {message}")
        return 1

    print(f"  [ok] tracked paths: no artifacts/.venv/cache/key/database/image/log files")
    print(f"  [ok] .gitignore: runtime dirs ignored ({len(IGNORED_PROBES)} probes); source dirs not ignored ({len(NOT_IGNORED_PROBES)} probes)")
    print(f"  [ok] secrets: scanned {len(text_files)} tracked text files; no flag/API-key/private-key/Bearer/token-hash findings")
    if artifacts_present:
        print(f"  [ok] local-artifact cross-check: {local_checked} local secret value(s) compared; none found in tracked files")
    else:
        print("  [skip] local-artifact cross-check: artifacts/ not present (CI checkout)")
    print("  [ok] personal paths: no machine-specific absolute paths")
    print(f"  [ok] markdown links: {links_checked} relative link(s) resolve to tracked content")
    print()
    print("PASS: repository is ready for the initial commit / upload.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
