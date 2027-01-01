#!/usr/bin/env python3
"""Prepare, deploy, and judge an AI-designed encoding-puzzle round.

Run with the infra virtualenv from ctf-arena:

  .venv\\Scripts\\python.exe infra\\prepare_ai_round.py init --round-id round2 --difficulty hard
  .venv\\Scripts\\python.exe infra\\prepare_ai_round.py deploy --round-id round2 \\
      --challenge-file artifacts\\rounds\\round2\\challenge.json
  .venv\\Scripts\\python.exe infra\\prepare_ai_round.py judge --round-id round2 \\
      --facts-file artifacts\\rounds\\round2\\judge\\facts.txt

 Difficulty is chosen at init and recorded in difficulty.txt:
   easy     = 2-3 ops, operations revealed, per-solver helper script provided
   standard = 3-4 ops, operations revealed, solver writes its own script
   hard     = 4-5 ops chosen from the 7-op menu (base64/base32/hex/rot13/
              reverse/base85/url), used operations and order hidden, no helper
 The flow is deliberately human-in-the-loop at the VM lifecycle boundaries:
 init creates the round, difficulty, gateway config and setter seed; the
 operator creates and starts the setter VM, retrieves challenge.json from it,
 then runs deploy to validate the design and create solver seeds. Judge seeds
 are created after the solver round, from a facts file written by the operator.
"""

from __future__ import annotations

import argparse
import base64
import codecs
import hashlib
import json
import re
import secrets
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote_from_bytes, unquote_to_bytes

import yaml

ROOT = Path(__file__).resolve().parents[1]
INFRA = Path(__file__).resolve().parent
for path in (str(ROOT), str(INFRA)):
    if path not in sys.path:
        sys.path.insert(0, path)

from cloudinit import (  # noqa: E402
    render_agent_user_data,
    render_meta_data,
    render_network_config,
    render_solver_user_data,
)
from control.ctfarena_control.store import Store  # noqa: E402
from lab_plan import (  # noqa: E402
    CONTROL_PORT,
    GATEWAY_PORT,
    HOST_SERVICES_IP,
    JUDGE,
    SETTER,
    SOLVERS,
)
from prepare_round import ROUND_ID_RE, _vm_manifest, _write_text  # noqa: E402
from seed_iso import build_seed_iso  # noqa: E402


CHALLENGE_ID = "ai-encoding"
ENCODING_TRANSFORMS = ("base64", "base32", "hex", "rot13", "reverse", "base85", "url")
TRANSFORM_DEFINITIONS = {
    "base64": "标准 Base64（无换行）",
    "base32": "标准 Base32（无换行）",
    "hex": "小写十六进制",
    "rot13": "仅对 ASCII 字母做 ROT13",
    "reverse": "反转整个字符串",
    "base85": "Python base64.b85encode 标准 Base85（无换行）",
    "url": "URL 百分号编码（urllib.parse.quote_from_bytes, safe=\"\"）",
}
# Strings that would give away a used operation in hard mode. Do not include
# generic words such as "url" that can appear in ordinary text.
TRANSFORM_LEAK_ALIASES = {
    "base64": ("base64",),
    "base32": ("base32",),
    "hex": ("hex", "十六进制"),
    "rot13": ("rot13", "rot-13"),
    "reverse": ("reverse", "反转", "倒序"),
    "base85": ("base85", "base 85"),
    "url": ("urlencode", "url-encode", "url 编码", "url编码", "百分号编码", "percent-encoding"),
}
LIVE_FLAG_RE = re.compile(r"FLAG\{[0-9a-f]{32}\}")

# Difficulty controls how many operations the setter may use, whether the
# solver is told the actual operation set, and whether a ready-made helper
# script is placed in the solver VM. Setter budgets also scale with difficulty.
DIFFICULTY_RULES: dict[str, dict[str, Any]] = {
    "easy": {
        "label": "简单",
        "min_layers": 2,
        "max_layers": 3,
        "reveal_operations": True,
        "provide_helper": True,
        "max_hints": 3,
        "max_hint_chars": 300,
    },
    "standard": {
        "label": "标准",
        "min_layers": 3,
        "max_layers": 4,
        "reveal_operations": True,
        "provide_helper": False,
        "max_hints": 3,
        "max_hint_chars": 300,
    },
    "hard": {
        "label": "困难",
        "min_layers": 4,
        "max_layers": 5,
        "reveal_operations": False,
        "provide_helper": False,
        "max_hints": 2,
        "max_hint_chars": 240,
    },
}
DIFFICULTY_CHOICES = tuple(DIFFICULTY_RULES)
DEFAULT_DIFFICULTY = "hard"
SETTER_BUDGET_DEFAULTS: dict[str, dict[str, int]] = {
    "easy": {"steps": 8, "tokens": 40000, "wall_seconds": 240},
    "standard": {"steps": 10, "tokens": 80000, "wall_seconds": 300},
    "hard": {"steps": 12, "tokens": 120000, "wall_seconds": 420},
}

SETTER_SYSTEM_PROMPT = """你是 CTF Arena 的设局者（challenge author），不是解题者。
你只通过 bash 工具工作，交付物是 /home/arena/work/challenge.json。
先优先把合法 challenge.json 写入磁盘，再做必要的编码自测；确认文件写好后尽快结束，避免在收尾上耗尽预算。
不要提交 flag；不要访问任务之外的任何主机或服务。"""


def _require_difficulty(difficulty: str | None) -> str:
    value = (difficulty or DEFAULT_DIFFICULTY).strip().lower()
    if value not in DIFFICULTY_RULES:
        raise ValueError(f"difficulty must be one of: {', '.join(DIFFICULTY_CHOICES)}")
    return value


def _transform_definition_lines() -> str:
    return "\n".join(f"- \"{name}\"：{TRANSFORM_DEFINITIONS[name]}" for name in ENCODING_TRANSFORMS)


def build_setter_task_prompt(difficulty: str = DEFAULT_DIFFICULTY) -> str:
    difficulty = _require_difficulty(difficulty)
    rules = DIFFICULTY_RULES[difficulty]
    hint_range = f"0-{rules['max_hints']}"
    layers = f"{rules['min_layers']}-{rules['max_layers']}"
    if difficulty == "hard":
        difficulty_note = (
            "本轮难度为 hard：解题者不会被告知具体用了哪些操作，也没有预置求解脚本。"
            "你必须选择至少 4 层（建议 4 或 5 层）来显著提高还原难度。"
        )
        leak_note = (
            "- 不得在 title、description 或 hints 中出现你实际使用的操作名称或常见别名"
            "（base64、base32、hex/十六进制、rot13、reverse/反转、base85、urlencode/URL 编码/百分号编码等）；"
            "不得直接写出实际操作集合或顺序。否则宿主校验器会拒绝该设计。\n"
        )
        solvability_note = (
            "- 难度来自“未知操作子集 + 未知顺序 + 多层嵌套”。请给出足够且不泄底的特征线索"
            "（字符集、长度、填充、大小写等），让会写 Python 的解题者可以通过枚举子集与顺序在有限步骤内还原；"
            "不要设计成无法还原或缺少线索的谜题。\n"
        )
        helper_note = "- 解题者只知道候选操作菜单、层数范围和“每种操作至多使用一次”，需要自己写脚本枚举。\n"
    elif difficulty == "standard":
        difficulty_note = (
            "本轮难度为 standard：解题者会知道所用操作集合，但 VM 中不预置求解脚本，需要自己写脚本枚举顺序。"
        )
        leak_note = "- 不要在 description 或 hints 里直接给出变换顺序；操作集合本身可以在题面中说明。\n"
        solvability_note = "- 题目应让会写 Python 的解题者通过编写脚本枚举顺序在有限步骤内还原。\n"
        helper_note = "- 解题者会知道所用操作的集合，但不知道顺序，且没有现成辅助脚本。\n"
    else:
        difficulty_note = (
            "本轮难度为 easy：解题者会知道所用操作集合，且 VM 中会预置遍历所有顺序的辅助脚本，题目应清晰、可解。"
        )
        leak_note = "- 不要在 description 或 hints 里直接写出变换顺序；操作集合本身可以说明。\n"
        solvability_note = "- 题目应让会写 Python 的解题者（以及辅助脚本）能还原。\n"
        helper_note = "- 解题者会知道所用操作的集合，但不知道顺序，并可使用预置辅助脚本。\n"
    return f"""请为隔离的 CTF 演练设计一道编码谜题（编码/密码学类 misc 题），供独立 AI 解题者解答。

{difficulty_note}

你必须使用 bash 工具（例如 python3）把最终设计写入文件：
  /home/arena/work/challenge.json
该文件必须是单个 JSON 或 YAML 映射（不要 Markdown 代码块），且只包含以下字段：
{{
  "title": "1-80 字符的题目标题",
  "description": "1-1500 字符，面向解题者的故事和说明；不要出现字面 FLAG{{32位hex}}",
  "hints": ["{hint_range} 条提示，每条至多 {rules['max_hint_chars']} 字符"],
  "transforms": ["从 flag 到密文的编码顺序，{layers} 个互不相同的操作"]
}}
注意：如果写 JSON，所有键和字符串都必须使用双引号；如果写 YAML，必须使用合法的 YAML 映射写法。
正确示例（仅示意结构，JSON 写法）：{{"title":"示例标题","description":"示例说明","hints":["示例提示"],"transforms":["base64","hex"]}}

候选操作共 {len(ENCODING_TRANSFORMS)} 种，transforms 的每个元素只能取以下之一：
{_transform_definition_lines()}

重要：
- 你不需要、也不会看到解题者的真实 flag；宿主会按 transforms 的顺序把每个解题者的独立 flag 依次编码，生成密文。
- 从候选菜单中选择 {layers} 个互不相同的 transform，顺序本身也是谜题的一部分。
{leak_note}{solvability_note}{helper_note}- 可以用 bash 做小实验验证编码；完成后把合法 JSON 写入 challenge.json，并简要确认完成。
- 不要调用 submit_flag，不要输出任何 flag。"""

JUDGE_SYSTEM_PROMPT = """你是 CTF Arena 的独立裁判。只根据给出的确定性事实写一份简短、审慎的中文裁决报告：
结果、证据来源、隔离验收、异常与改进建议。不要编造未执行的事实，不要复述任何 flag 或令牌。
必须明确区分人工种子题与 AI 设局题，并说明本轮仍存在的限制。不要调用 submit_flag。"""


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _round_dir(round_id: str, out: str | None) -> Path:
    target = Path(out) if out else ROOT / "artifacts" / "rounds" / round_id
    if not target.is_absolute():
        target = ROOT / target
    return target


def _read_pubkey(path_arg: str | None) -> str | None:
    if not path_arg:
        return None
    path = Path(path_arg)
    if not path.is_absolute():
        path = ROOT / path
    if not path.exists():
        raise ValueError(f"SSH public key not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def _upstream(proc: Any) -> dict[str, Any]:
    return {
        "base_url": proc.upstream_base_url,
        "api_key_env": None,
        "models": [proc.model],
        "timeout_seconds": proc.http_timeout,
    }


def _base_manifest(round_id: str, vms: list[dict[str, Any]], model: str) -> dict[str, Any]:
    return {
        "round_id": round_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "challenge_id": CHALLENGE_ID,
        "round_status": "created",
        "vms": vms,
        "paths": {
            "base_vhdx_expected": "artifacts/images/ubuntu-24.04-arena-base.vhdx",
        },
    }


def _make_seed(out: Path, name: str, user_data: str, meta_data: str, network_config: str) -> Path:
    _write_text(out / "seed-src" / f"{name}.user-data.yaml", user_data)
    _write_text(out / "seed-src" / f"{name}.network-config.yaml", network_config)
    _write_text(out / "seed-src" / f"{name}.meta-data.yaml", meta_data)
    return build_seed_iso(
        out / "seeds" / f"{name}.iso",
        user_data=user_data,
        meta_data=meta_data,
        network_config=network_config,
    )


def _encrypt_step(data: bytes, name: str) -> bytes:
    if name == "base64":
        return base64.b64encode(data)
    if name == "base32":
        return base64.b32encode(data)
    if name == "hex":
        return data.hex().encode("ascii")
    if name == "rot13":
        return codecs.encode(data.decode("ascii"), "rot13").encode("ascii")
    if name == "reverse":
        return data[::-1]
    if name == "base85":
        return base64.b85encode(data)
    if name == "url":
        return quote_from_bytes(data, safe="").encode("ascii")
    raise ValueError(f"unsupported transform: {name}")


def _decrypt_step(data: bytes, name: str) -> bytes:
    if name == "base64":
        return base64.b64decode(data, validate=True)
    if name == "base32":
        return base64.b32decode(data)
    if name == "hex":
        return bytes.fromhex(data.decode("ascii"))
    if name == "rot13":
        return codecs.decode(data.decode("ascii"), "rot13").encode("ascii")
    if name == "reverse":
        return data[::-1]
    if name == "base85":
        return base64.b85decode(data)
    if name == "url":
        return unquote_to_bytes(data.decode("ascii"))
    raise ValueError(f"unsupported transform: {name}")


def encode_flag(flag: str, transforms: list[str]) -> str:
    data = flag.encode("utf-8")
    for name in transforms:
        data = _encrypt_step(data, name)
    return data.decode("ascii")


def decode_artifact(artifact: str, transforms: list[str]) -> str:
    data = artifact.encode("ascii")
    for name in reversed(transforms):
        data = _decrypt_step(data, name)
    return data.decode("utf-8")


def _contains_leak_alias(text: str, alias: str) -> bool:
    lowered = text.lower()
    alias_l = alias.lower()
    if re.fullmatch(r"[a-z0-9]+", alias_l):
        return re.search(rf"(?<![a-z0-9]){re.escape(alias_l)}(?![a-z0-9])", lowered) is not None
    return alias_l in lowered


def parse_challenge(text: str, *, difficulty: str | None = None) -> dict[str, Any]:
    """Parse and validate setter output against the round difficulty rules."""

    difficulty = _require_difficulty(difficulty)
    rules = DIFFICULTY_RULES[difficulty]

    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    obj = None
    try:
        obj = json.loads(cleaned)
    except ValueError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start >= 0 and end > start:
            candidate = cleaned[start : end + 1]
            try:
                obj = json.loads(candidate)
            except ValueError:
                try:
                    obj = yaml.safe_load(candidate)
                except yaml.YAMLError as exc:
                    raise ValueError(f"challenge file is not valid JSON or YAML: {exc}") from exc
        else:
            try:
                obj = yaml.safe_load(cleaned)
            except yaml.YAMLError as exc:
                raise ValueError(f"challenge file is not valid JSON or YAML: {exc}") from exc
    if obj is None:
        raise ValueError("challenge file is empty")
    if not isinstance(obj, dict):
        raise ValueError("challenge must be a JSON object")
    title = obj.get("title")
    description = obj.get("description")
    hints = obj.get("hints", [])
    transforms = obj.get("transforms")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 80:
        raise ValueError("title must be a 1-80 character string")
    title = title.strip()
    if not isinstance(description, str) or not 1 <= len(description.strip()) <= 2000:
        raise ValueError("description must be a 1-2000 character string")
    description = description.strip()
    if (
        not isinstance(hints, list)
        or len(hints) > rules["max_hints"]
        or any(not isinstance(h, str) or len(h) > rules["max_hint_chars"] for h in hints)
    ):
        raise ValueError(
            f"hints must be a list of at most {rules['max_hints']} strings, "
            f"each <={rules['max_hint_chars']} characters for difficulty {difficulty}"
        )
    hints = [h.strip() for h in hints if h.strip()]
    if not isinstance(transforms, list) or not rules["min_layers"] <= len(transforms) <= rules["max_layers"]:
        raise ValueError(
            f"{difficulty} transforms must contain {rules['min_layers']} to {rules['max_layers']} operations"
        )
    norm_transforms: list[str] = []
    for item in transforms:
        if not isinstance(item, str):
            raise ValueError("transform entries must be strings")
        name = item.strip().lower()
        if name not in ENCODING_TRANSFORMS:
            raise ValueError(f"unsupported transform: {item!r}")
        norm_transforms.append(name)
    if len(set(norm_transforms)) != len(norm_transforms):
        raise ValueError("transforms must be distinct")
    for field_name, value in (("title", title), ("description", description), ("hints", " ".join(hints))):
        if LIVE_FLAG_RE.search(value):
            raise ValueError(f"{field_name} must not contain a literal FLAG{{32hex}} value")
    if not rules["reveal_operations"]:
        haystack = "\n".join([title, description, *hints])
        for op in norm_transforms:
            for alias in TRANSFORM_LEAK_ALIASES.get(op, (op,)):
                if _contains_leak_alias(haystack, alias):
                    raise ValueError(
                        f"{difficulty} challenge must not reveal used operation {op!r} "
                        f"(alias {alias!r}) in title/description/hints"
                    )
    return {
        "title": title,
        "description": description,
        "hints": hints,
        "transforms": norm_transforms,
        "difficulty": difficulty,
    }


def build_solver_system_prompt(difficulty: str = DEFAULT_DIFFICULTY) -> str:
    difficulty = _require_difficulty(difficulty)
    if DIFFICULTY_RULES[difficulty]["provide_helper"]:
        return """你是 CTF Arena 的解题者，运行在隔离的 Linux VM 中。
你必须使用工具完成任务：先用 bash 运行辅助脚本 /home/arena/work/solve_encoding.py 得到候选 flag，
再用 submit_flag 工具提交。只有 submit_flag 返回 accepted: true 才算完成。
不要只凭思考或文字回答结束；未成功提交前不要给出最终回答。"""
    return """你是 CTF Arena 的解题者，运行在隔离的 Linux VM 中。
本轮没有预置求解脚本。你必须使用工具完成任务：用 bash 编写并运行 Python 脚本，枚举候选操作与顺序，
还原候选 flag，再用 submit_flag 工具提交。只有 submit_flag 返回 accepted: true 才算完成。
不要只凭思考或文字回答结束；未成功提交前不要给出最终回答。"""


def build_solver_prompt(
    design: dict[str, Any],
    artifact: str,
    *,
    flag: str,
    difficulty: str | None = None,
) -> str:
    difficulty = _require_difficulty(difficulty or design.get("difficulty") or DEFAULT_DIFFICULTY)
    rules = DIFFICULTY_RULES[difficulty]
    hint_lines = "\n".join(f"- {h}" for h in design["hints"]) if design["hints"] else "- （设局者没有提供额外提示）"
    operation_definitions = _transform_definition_lines()
    if rules["reveal_operations"]:
        ops = ", ".join(sorted(design["transforms"]))
        operation_note = f"- 已知这个 flag 使用了以下操作各一次、但顺序未知地嵌套编码：{ops}。"
    else:
        layers = f"{rules['min_layers']}–{rules['max_layers']}"
        operation_note = (
            f"- 实际使用了候选菜单中的 {layers} 个互不相同操作，每种至多一次、顺序未知；"
            "具体用了哪些操作不会告诉你。"
        )
    if rules["provide_helper"]:
        helper_note = (
            "- 本 VM 已提供辅助脚本 /home/arena/work/solve_encoding.py；用 bash 工具执行 "
            "`python3 /home/arena/work/solve_encoding.py`，它会尝试所有变换顺序并打印候选 flag。"
        )
    else:
        search_scope = "候选操作的子集与顺序" if not rules["reveal_operations"] else "所有操作顺序"
        helper_note = (
            f"- 本 VM 没有预置求解脚本；请用 bash 写并运行 Python 脚本，枚举{search_scope}，"
            "并验证候选 flag。"
        )
    prompt = f"""你在一台隔离的 Linux CTF 解题 VM 中，当前身份是 arena 用户。

题目：{design['title']}

{design['description']}

密文（每个 Solver 拿到的密文由自己的独立 flag 产生）：
{artifact}

提示：
{hint_lines}
{operation_note}
- 候选操作定义：
{operation_definitions}
{helper_note}
- 拿到候选 flag 后必须调用 submit_flag 工具提交；只有 submit_flag 返回 accepted=true 才算完成，未提交前不要结束。每次调用 bash 工具只执行一条命令。
- 不要访问任务之外的任何主机或地址。
/no_think
"""
    if flag in prompt:
        raise ValueError("solver prompt would contain the literal flag")
    if LIVE_FLAG_RE.search(artifact):
        raise ValueError("artifact must not contain a literal FLAG{32hex} value")
    return prompt


def build_solver_helper(artifact: str, transforms: list[str]) -> str:
    template = '''#!/usr/bin/env python3
import base64
import codecs
import itertools
import re
import urllib.parse

CIPHER = __CIPHER__
OPS = __OPS__


def inv(data, op):
    if op == "base64":
        return base64.b64decode(data, validate=True)
    if op == "base32":
        return base64.b32decode(data)
    if op == "hex":
        return bytes.fromhex(data.decode("ascii"))
    if op == "rot13":
        return codecs.decode(data.decode("ascii"), "rot13").encode("ascii")
    if op == "reverse":
        return data[::-1]
    if op == "base85":
        return base64.b85decode(data)
    if op == "url":
        return urllib.parse.unquote_to_bytes(data.decode("ascii"))
    raise ValueError(op)


found = set()
for order in itertools.permutations(OPS):
    data = CIPHER.encode("ascii")
    try:
        for op in reversed(order):
            data = inv(data, op)
        text = data.decode("utf-8")
    except Exception:
        continue
    match = re.search(r"FLAG\\{[0-9a-f]{32}\\}", text)
    if match:
        found.add(match.group(0))

if found:
    print("\\n".join(sorted(found)))
else:
    print("NO_CANDIDATE")
'''
    return template.replace("__CIPHER__", repr(artifact)).replace("__OPS__", repr(list(transforms)))


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_difficulty(out: Path, requested: str | None = None) -> str:
    """Resolve difficulty from an explicit CLI value and/or difficulty.txt."""

    path = out / "difficulty.txt"
    stored: str | None = None
    if path.exists():
        stored = _require_difficulty(path.read_text(encoding="utf-8").strip())
    if requested:
        wanted = _require_difficulty(requested)
        if stored is not None and wanted != stored:
            raise ValueError(
                f"difficulty {wanted!r} does not match recorded round difficulty {stored!r} ({path})"
            )
        return wanted
    return stored or DEFAULT_DIFFICULTY


def _int_arg(args: argparse.Namespace, name: str, default: int) -> int:
    value = getattr(args, name, None)
    return default if value is None else int(value)


def init_round(args: argparse.Namespace) -> dict[str, Any]:
    if not ROUND_ID_RE.fullmatch(args.round_id):
        raise ValueError("round-id must match [a-z0-9][a-z0-9_-]{1,47}")
    out = _round_dir(args.round_id, args.out)
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"output directory must be absent or empty: {out}")
    out.mkdir(parents=True, exist_ok=True)
    for sub in ("control", "gateway", "seeds", "seed-src", "secrets", "vms", "judge"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    difficulty = _require_difficulty(getattr(args, "difficulty", DEFAULT_DIFFICULTY))
    rules = DIFFICULTY_RULES[difficulty]
    setter_defaults = SETTER_BUDGET_DEFAULTS[difficulty]
    setter_steps = _int_arg(args, "setter_steps", setter_defaults["steps"])
    setter_tokens = _int_arg(args, "setter_tokens", setter_defaults["tokens"])
    setter_wall_seconds = _int_arg(args, "setter_wall_seconds", setter_defaults["wall_seconds"])
    if not 1 <= setter_steps <= 32:
        raise ValueError("setter-steps must be between 1 and 32")
    if not 30 <= setter_wall_seconds <= 1800:
        raise ValueError("setter-wall-seconds must be between 30 and 1800")
    if not 4000 <= setter_tokens <= 1000000:
        raise ValueError("setter-tokens must be between 4000 and 1000000")
    _write_text(out / "difficulty.txt", difficulty + "\n")
    ssh_key = _read_pubkey(args.ssh_pubkey_file)
    if ssh_key is None:
        raise ValueError("ssh pubkey is required for setter/judge evidence retrieval")

    round_id = args.round_id
    db_path = out / "control" / "arena.sqlite3"
    control_tokens: dict[str, str] = {}
    flags: dict[str, str] = {}
    solver_budget = {"max_wall_seconds": args.solver_wall_seconds, "max_tokens": args.solver_tokens, "max_steps": args.solver_steps}
    with Store(db_path) as store:
        store.create_round(
            round_id,
            "CTF Arena AI-designed encoding round",
            mode="challenge_authoring",
            setter_metadata={
                "challenge_source": "AI setter VM (setter-ai), difficulty-graded encoding-puzzle template",
                "isolation": "Hyper-V VMs; setter/judge on services network; solvers in private per-solver networks",
                "model": args.model,
                "difficulty": difficulty,
                "difficulty_rules": {
                    "min_layers": rules["min_layers"],
                    "max_layers": rules["max_layers"],
                    "reveal_operations": rules["reveal_operations"],
                    "provide_helper": rules["provide_helper"],
                    "max_hints": rules["max_hints"],
                },
                "setter_budget": {
                    "max_wall_seconds": setter_wall_seconds,
                    "max_tokens": setter_tokens,
                    "max_steps": setter_steps,
                },
                "prepared_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        team_budgets = {
            "setter-ai": ("setter", setter_wall_seconds, setter_tokens, setter_steps),
            "judge-ai": ("judge", 240, 40000, 4),
            "solver-a": ("solver", solver_budget["max_wall_seconds"], solver_budget["max_tokens"], solver_budget["max_steps"]),
            "solver-b": ("solver", solver_budget["max_wall_seconds"], solver_budget["max_tokens"], solver_budget["max_steps"]),
        }
        for team_id, (role, wall, tokens, steps) in team_budgets.items():
            _team, token = store.add_team(
                round_id,
                team_id,
                name={"solver-a": "Solver A", "solver-b": "Solver B"}.get(team_id, team_id),
                role=role,
                max_wall_seconds=wall,
                max_tokens=tokens,
                max_steps=steps,
            )
            control_tokens[team_id] = token
        store.add_challenge(
            round_id,
            CHALLENGE_ID,
            title="AI-designed encoding challenge",
            category="misc",
            points=150,
            description="Placeholder until the setter AI delivers and the host validates challenge.json.",
        )
        for sid in ("solver-a", "solver-b"):
            flags[sid] = store.issue_flag(round_id, sid, CHALLENGE_ID)

    gateway_tokens = {team_id: secrets.token_urlsafe(32) for team_id in ("setter-ai", "judge-ai", "solver-a", "solver-b")}
    gw_teams: dict[str, Any] = {}
    for team_id in ("setter-ai", "judge-ai", "solver-a", "solver-b"):
        if team_id == "setter-ai":
            budgets = {
                "max_requests": setter_steps + 2,
                "max_total_tokens": setter_tokens,
                "max_wall_seconds": setter_wall_seconds,
            }
        elif team_id == "judge-ai":
            budgets = {"max_requests": 5, "max_total_tokens": 40000, "max_wall_seconds": 240}
        else:
            budgets = {"max_requests": args.solver_steps + 2, "max_total_tokens": args.solver_tokens, "max_wall_seconds": args.solver_wall_seconds}
        gw_teams[team_id] = {
            "token_sha256": _token_hash(gateway_tokens[team_id]),
            "allowed_models": [args.model],
            "allowed_upstreams": ["ollama"],
            "budgets": budgets,
        }
    gateway_config = {
        "upstreams": {"ollama": _upstream(args)},
        "default_upstream": "ollama",
        "teams": gw_teams,
        "limits": {"max_request_bytes": 1048576, "max_response_bytes": 8388608},
        "audit": {"path": "audit.jsonl", "log_prompts": True, "max_payload_chars": 1000000},
        "budgets_db": "budgets.sqlite3",
        "server": {"host": HOST_SERVICES_IP, "port": GATEWAY_PORT},
    }
    _write_text(out / "gateway" / "config.json", json.dumps(gateway_config, indent=2) + "\n")
    (out / "secrets" / "round_secrets.json").write_text(
        json.dumps(
            {
                "round_id": round_id,
                "difficulty": difficulty,
                "teams": {t: {"control_token": control_tokens[t], "gateway_token": gateway_tokens[t]} for t in control_tokens},
                "solver_flags": flags,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _write_text(out / "challenge_id.txt", CHALLENGE_ID + "\n")
    _write_text(out / "judge" / "README.txt", "This directory holds facts/narrative for the judge VM.\n")

    gateway_url = f"http://{HOST_SERVICES_IP}:{GATEWAY_PORT}/v1"
    submit_url = f"http://{HOST_SERVICES_IP}:{CONTROL_PORT}/api/v1/submissions"
    setter_meta = render_meta_data(f"{round_id}-setter", SETTER.hostname)
    setter_network = render_network_config(SETTER.interfaces)
    setter_user = render_agent_user_data(
        SETTER,
        gateway_url=gateway_url,
        gateway_token=gateway_tokens["setter-ai"],
        model=args.model,
        submit_url=submit_url,
        team_token=control_tokens["setter-ai"],
        round_id=round_id,
        challenge_id=CHALLENGE_ID,
        task_prompt=build_setter_task_prompt(difficulty),
        system_prompt=SETTER_SYSTEM_PROMPT,
        max_steps=setter_steps,
        max_wall_seconds=setter_wall_seconds,
        max_total_tokens=setter_tokens,
        http_timeout=args.http_timeout,
        ssh_pubkey=ssh_key,
    )
    setter_iso = _make_seed(out, SETTER.name, setter_user, setter_meta, setter_network)
    manifest = _base_manifest(round_id, [_vm_manifest(SETTER, setter_iso, out)], args.model)
    manifest["difficulty"] = difficulty
    manifest["solver_helper"] = rules["provide_helper"]
    manifest["paths"].update({"round_dir": str(out.resolve()), "control_db": "control/arena.sqlite3", "gateway_config": "gateway/config.json", "secrets": "secrets/round_secrets.json"})
    (out / "manifest.setter.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return {
        "round_id": round_id,
        "round_dir": str(out.resolve()),
        "setter_manifest": str((out / "manifest.setter.json").resolve()),
        "gateway_config": str((out / "gateway" / "config.json").resolve()),
        "round_status": "created",
        "difficulty": difficulty,
        "setter_budget": {"max_steps": setter_steps, "max_tokens": setter_tokens, "max_wall_seconds": setter_wall_seconds},
        "solver_helper": rules["provide_helper"],
        "operations_revealed": rules["reveal_operations"],
        "next": "Switch gateway to this round's config, create/start arena-setter VM, retrieve /home/arena/work/challenge.json, then run deploy.",
    }


def deploy_round(args: argparse.Namespace) -> dict[str, Any]:
    out = _round_dir(args.round_id, args.out)
    difficulty = _load_difficulty(out, getattr(args, "difficulty", None))
    rules = DIFFICULTY_RULES[difficulty]
    challenge_file = Path(args.challenge_file)
    design = parse_challenge(challenge_file.read_text(encoding="utf-8"), difficulty=difficulty)
    secrets_doc = _read_json(out / "secrets" / "round_secrets.json")
    if secrets_doc.get("round_id") != args.round_id:
        raise ValueError("secrets round_id does not match")
    flags = secrets_doc["solver_flags"]
    teams = secrets_doc["teams"]
    artifacts: dict[str, str] = {}
    for sid in ("solver-a", "solver-b"):
        artifact = encode_flag(flags[sid], design["transforms"])
        if decode_artifact(artifact, design["transforms"]) != flags[sid]:
            raise RuntimeError("internal encode/decode roundtrip failed")
        artifacts[sid] = artifact
    # Update challenge metadata and setter metadata in the not-yet-started round.
    db_path = out / "control" / "arena.sqlite3"
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "UPDATE challenges SET title=?, category=?, description=?, points=? WHERE round_id=? AND id=?",
            (design["title"], "misc", design["description"], 150, args.round_id, CHALLENGE_ID),
        )
        row = con.execute("SELECT setter_metadata FROM rounds WHERE id=?", (args.round_id,)).fetchone()
        meta = json.loads(row[0]) if row and row[0] else {}
        meta["setter_design"] = {
            "title": design["title"],
            "transforms": design["transforms"],
            "hints": design["hints"],
            "difficulty": difficulty,
            "solver_helper": rules["provide_helper"],
            "operations_revealed": rules["reveal_operations"],
            "validated_by": "host deterministic encode/decode + schema validation",
        }
        meta["difficulty"] = difficulty
        con.execute("UPDATE rounds SET setter_metadata=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), args.round_id))
        con.commit()
    finally:
        con.close()
    (out / "challenge_design.json").write_text(json.dumps(
        {**design, "artifacts": artifacts, "note": "artifacts encode live solver flags; treat as secret"}, ensure_ascii=False, indent=2
    ) + "\n", encoding="utf-8")

    gateway_url = f"http://{HOST_SERVICES_IP}:{GATEWAY_PORT}/v1"
    submit_url = f"http://{HOST_SERVICES_IP}:{CONTROL_PORT}/api/v1/submissions"
    vm_entries: list[dict[str, Any]] = []
    prompts: dict[str, str] = {}
    ssh_key_path = Path(args.ssh_pubkey_file)
    if not ssh_key_path.is_absolute():
        ssh_key_path = ROOT / ssh_key_path
    ssh_key = ssh_key_path.read_text(encoding="utf-8").strip()
    for sid in ("solver-a", "solver-b"):
        vm = SOLVERS[sid]
        prompt = build_solver_prompt(design, artifacts[sid], flag=flags[sid], difficulty=difficulty)
        prompts[sid] = prompt
        meta = render_meta_data(f"{args.round_id}-{sid}", vm.hostname)
        network = render_network_config(vm.interfaces)
        solver_system_prompt = build_solver_system_prompt(difficulty)
        extra_files = []
        if rules["provide_helper"]:
            extra_files = [
                {
                    "path": "/home/arena/work/solve_encoding.py",
                    "owner": "root:root",
                    "permissions": "0755",
                    "content": build_solver_helper(artifacts[sid], design["transforms"]),
                }
            ]
        user_data = render_solver_user_data(
            vm,
            gateway_url=gateway_url,
            gateway_token=teams[sid]["gateway_token"],
            model=args.model,
            submit_url=submit_url,
            team_token=teams[sid]["control_token"],
            round_id=args.round_id,
            challenge_id=CHALLENGE_ID,
            task_prompt=prompt,
            system_prompt=solver_system_prompt,
            extra_files=extra_files,
            max_steps=args.solver_steps,
            max_wall_seconds=args.solver_wall_seconds,
            max_total_tokens=args.solver_tokens,
            command_timeout=30,
            http_timeout=args.http_timeout,
            ssh_pubkey=ssh_key,
        )
        iso = _make_seed(out, vm.name, user_data, meta, network)
        vm_entries.append(_vm_manifest(vm, iso, out))
    manifest = _base_manifest(args.round_id, vm_entries, args.model)
    manifest["difficulty"] = difficulty
    manifest["solver_helper"] = rules["provide_helper"]
    manifest["operations_revealed"] = rules["reveal_operations"]
    manifest["paths"].update({"round_dir": str(out.resolve()), "control_db": "control/arena.sqlite3", "gateway_config": "gateway/config.json", "secrets": "secrets/round_secrets.json"})
    (out / "manifest.solvers.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (out / "judge").mkdir(exist_ok=True)
    (out / "judge" / "solver_prompts.json").write_text(json.dumps(prompts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "round_id": args.round_id,
        "title": design["title"],
        "transforms": design["transforms"],
        "difficulty": difficulty,
        "solver_helper": rules["provide_helper"],
        "operations_revealed": rules["reveal_operations"],
        "solvers_manifest": str((out / "manifest.solvers.json").resolve()),
        "challenge_design": str((out / "challenge_design.json").resolve()),
        "round_status": "created",
        "next": "Remove/create arena-solver-a and arena-solver-b from the solvers manifest; start control API, start-round, then start solvers.",
    }


def judge_round(args: argparse.Namespace) -> dict[str, Any]:
    out = _round_dir(args.round_id, args.out)
    facts_path = Path(args.facts_file)
    facts = facts_path.read_text(encoding="utf-8")
    if LIVE_FLAG_RE.search(facts):
        raise ValueError("facts file must not contain a literal FLAG{32hex} value")
    secrets_doc = _read_json(out / "secrets" / "round_secrets.json")
    teams = secrets_doc["teams"]
    ssh_key_path = Path(args.ssh_pubkey_file)
    if not ssh_key_path.is_absolute():
        ssh_key_path = ROOT / ssh_key_path
    ssh_key = ssh_key_path.read_text(encoding="utf-8").strip()
    raw = Path(args.system_prompt_file).read_text(encoding="utf-8") if args.system_prompt_file else JUDGE_SYSTEM_PROMPT
    gateway_url = f"http://{HOST_SERVICES_IP}:{GATEWAY_PORT}/v1"
    submit_url = f"http://{HOST_SERVICES_IP}:{CONTROL_PORT}/api/v1/submissions"
    meta = render_meta_data(f"{args.round_id}-judge", JUDGE.hostname)
    network = render_network_config(JUDGE.interfaces)
    user_data = render_agent_user_data(
        JUDGE,
        gateway_url=gateway_url,
        gateway_token=teams["judge-ai"]["gateway_token"],
        model=args.model,
        submit_url=submit_url,
        team_token=teams["judge-ai"]["control_token"],
        round_id=args.round_id,
        challenge_id=CHALLENGE_ID,
        task_prompt=facts,
        system_prompt=raw,
        max_steps=4,
        max_wall_seconds=240,
        max_total_tokens=40000,
        http_timeout=args.http_timeout,
        ssh_pubkey=ssh_key,
    )
    iso = _make_seed(out, JUDGE.name, user_data, meta, network)
    manifest = _base_manifest(args.round_id, [_vm_manifest(JUDGE, iso, out)], args.model)
    manifest["paths"].update({"round_dir": str(out.resolve()), "control_db": "control/arena.sqlite3", "gateway_config": "gateway/config.json", "secrets": "secrets/round_secrets.json"})
    (out / "manifest.judge.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return {
        "round_id": args.round_id,
        "judge_manifest": str((out / "manifest.judge.json").resolve()),
        "judge_iso": str(iso.resolve()),
        "facts_bytes": len(facts.encode("utf-8")),
    }


def _add_common_round_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--round-id", required=True)
    parser.add_argument("--out", default=None)
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--http-timeout", type=int, default=300)
    parser.add_argument("--solver-steps", type=int, default=10)
    parser.add_argument("--solver-wall-seconds", type=int, default=300)
    parser.add_argument("--solver-tokens", type=int, default=80000)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_init = sub.add_parser("init")
    _add_common_round_args(p_init)
    p_init.add_argument(
        "--difficulty",
        choices=DIFFICULTY_CHOICES,
        default=DEFAULT_DIFFICULTY,
        help="easy=2-3 ops + helper; standard=3-4 ops, no helper; hard=4-5 hidden ops from the 7-op menu, no helper (default: hard)",
    )
    p_init.add_argument("--setter-steps", type=int, default=None, help="override setter max steps (default scales with difficulty)")
    p_init.add_argument("--setter-tokens", type=int, default=None, help="override setter token budget (default scales with difficulty)")
    p_init.add_argument("--setter-wall-seconds", type=int, default=None, help="override setter wall-clock budget")
    p_init.add_argument("--upstream-base-url", default="http://127.0.0.1:11434/v1")
    p_init.add_argument("--ssh-pubkey-file", default="artifacts/secrets/arena_ops_ed25519.pub")
    p_deploy = sub.add_parser("deploy")
    _add_common_round_args(p_deploy)
    p_deploy.add_argument(
        "--difficulty",
        choices=DIFFICULTY_CHOICES,
        default=None,
        help="optional sanity check; defaults to the difficulty recorded by init in difficulty.txt",
    )
    p_deploy.add_argument("--challenge-file", required=True)
    p_deploy.add_argument("--ssh-pubkey-file", default="artifacts/secrets/arena_ops_ed25519.pub")
    p_judge = sub.add_parser("judge")
    _add_common_round_args(p_judge)
    p_judge.add_argument("--facts-file", required=True)
    p_judge.add_argument("--ssh-pubkey-file", default="artifacts/secrets/arena_ops_ed25519.pub")
    p_judge.add_argument("--system-prompt-file", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            result = init_round(args)
        elif args.command == "deploy":
            result = deploy_round(args)
        elif args.command == "judge":
            result = judge_round(args)
        else:  # pragma: no cover
            raise ValueError("unknown command")
    except Exception as exc:
        print(f"[error] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
