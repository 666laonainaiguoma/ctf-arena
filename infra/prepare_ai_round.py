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
   hard     = exactly 6 distinct operations chosen from the 10-op menu
              (base64/base64url/base32/hex/base85/url/rot13/reverse/
              caesar:<shift>/railfence:<rails>), at least one parameterized
              operation, hidden set/order/parameters, no hints, no helper,
              strict anti-fingerprint text validation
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
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache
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
HARD_TRANSFORM_TYPES = (
    "base64",
    "base64url",
    "base32",
    "hex",
    "base85",
    "url",
    "rot13",
    "reverse",
    "caesar",
    "railfence",
)
HARD_TRANSFORM_MENU = (
    "base64",
    "base64url",
    "base32",
    "hex",
    "base85",
    "url",
    "rot13",
    "reverse",
    "caesar:<shift>",
    "railfence:<rails>",
)
# Convenience aliases for callers/tests that refer to the hard menu by a
# shorter name.  HARD_TRANSFORM_TYPES holds the 10 operation types;
# HARD_TRANSFORM_MENU holds the labels shown to the setter/solver.
HARD_TRANSFORMS = HARD_TRANSFORM_TYPES
HARD_MENU = HARD_TRANSFORM_MENU
PARAMETERIZED_TRANSFORMS = ("caesar", "railfence")
CAESAR_SHIFTS = tuple(shift for shift in range(1, 26) if shift != 13)
RAILFENCE_RAILS = (2, 3, 4, 5)
SAMPLE_FLAG = "FLAG{" + "0123456789abcdef" * 2 + "}"
TRANSFORM_DEFINITIONS = {
    "base64": "标准 Base64（无换行）",
    "base64url": (
        "URL 安全的 Base64（Python base64.urlsafe_b64encode/urlsafe_b64decode，"
        "使用 \"-\" 与 \"_\"，保留 \"=\" 填充，无换行）"
    ),
    "base32": "标准 Base32（无换行）",
    "hex": "小写十六进制",
    "rot13": "仅对 ASCII 字母做 ROT13",
    "reverse": "反转整个字符串",
    "base85": "Python base64.b85encode 标准 Base85（无换行）",
    "url": "URL 百分号编码（urllib.parse.quote_from_bytes, safe=\"\"）",
    "caesar": (
        "凯撒位移：仅对 ASCII 字母按 shift 右移；shift 范围 1-25 且不能等于 13；"
        "写法 \"caesar:<shift>\""
    ),
    "railfence": (
        "栅栏（Rail Fence）：把 ASCII 字符串逐字符按 zigzag 写入 rails 行，再逐行读出；"
        "rails 范围 2-5；写法 \"railfence:<rails>\""
    ),
}
# Every hard-menu operation name and common alias is forbidden in hard
# title/description/hints, including operations that are not used.  This
# prevents a setter from leaking the used subset by naming "decoys".
TRANSFORM_LEAK_ALIASES = {
    "base64url": (
        "base64url",
        "base64-url",
        "base64 url",
        "base64_url",
        "b64url",
        "urlsafe",
        "url-safe base64",
        "url safe base64",
    ),
    "base64": ("base64", "base-64", "base 64", "b64"),
    "base32": ("base32", "base-32", "base 32", "b32"),
    "base85": ("base85", "base-85", "base 85", "b85", "ascii85", "ascii-85", "ascii 85"),
    "hex": ("hex", "hexadecimal", "十六进制", "16进制", "16 进制"),
    "url": (
        "url",
        "urlencode",
        "url-encode",
        "url encode",
        "urlencoded",
        "urls",
        "percent-encoding",
        "percent encoding",
        "百分号编码",
        "百分比编码",
    ),
    "rot13": ("rot13", "rot-13", "rot 13"),
    "reverse": ("reverse", "reversed", "reversal", "反转", "倒序", "逆序", "倒置", "颠倒"),
    "caesar": ("caesar", "caesars", "caesar cipher", "凯撒", "恺撒"),
    "railfence": ("railfence", "rail fence", "rail-fence", "rail", "rails", "栅栏", "折线"),
}
# Structural fingerprints that the round5 Judge identified, plus common
# English equivalents.  Operation aliases above are checked first.
HARD_FINGERPRINT_TERMS = (
    "=",
    "%",
    "等号",
    "百分号",
    "填充",
    "padding",
    "长度",
    "位数",
    "倍数",
    "字符集",
    "字母表",
    "大小写",
    "大写",
    "小写",
    "对称",
    "偏移",
    "移位",
    "位移",
    "循环",
    "镜像",
    "回文",
    "分组",
    "每组",
    "换位",
    "替换",
    "zigzag",
    "zig-zag",
    "zig zag",
    "length",
    "charset",
    "character set",
    "alphabet",
    "uppercase",
    "lowercase",
    "upper case",
    "lower case",
    "symmetry",
    "symmetric",
    "offset",
    "shift",
    "mirror",
    "palindrome",
    "substitution",
    "transposition",
    "row-wise",
    "rowwise",
)
# Direct descriptions of layer count or order.  Conservative by design: a
# hard story should never need "先…再…", "顺序", "依次", "6 层", etc.
HARD_FINGERPRINT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("layer-index pattern", re.compile(r"第\s*(?:[0-9]+|[零一二三四五六七八九十百两]+)\s*层")),
    ("layer-count pattern", re.compile(r"(?<![0-9])[0-9]+\s*层")),
    ("layer-count pattern", re.compile(r"[二三四五六七八九十两]\s*层")),
    ("layer-position pattern", re.compile(r"最(?:内|外|里|表)层")),
    ("order pattern", re.compile(r"(?:依次|顺序|先后|次序|从内到外|从外到内|由内而外|由外而内|自内而外|自外而内)")),
    ("order pattern", re.compile(r"先(?!生)[^。！？\n]{0,40}?(?:再|然后|接着|随后|之后)")),
    ("step pattern", re.compile(r"第\s*(?:[0-9]+|[零一二三四五六七八九十百两]+)\s*步")),
    ("step pattern", re.compile(r"(?:[0-9]+|[二三四五六七八九十两]+)\s*(?:步|阶段|回合)")),
    (
        "layer-count pattern",
        re.compile(
            r"\b(?:[2-9]|1[0-9]|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
            r"[\s-]+(?:layers?|rounds?|stages?|steps?|rows?)\b"
        ),
    ),
    (
        "layer-count pattern",
        re.compile(r"\b(?:layers?|rounds?|stages?|steps?|rows?)\s*(?:=|:|of)?\s*(?:[2-9]|1[0-9])\b"),
    ),
    (
        "layer-index pattern",
        re.compile(
            r"\b(?:first|second|third|fourth|fifth|sixth|seventh|innermost|outermost)"
            r"\s+(?:layer|round|stage|step)\b"
        ),
    ),
    (
        "order pattern",
        re.compile(
            r"\b(?:in order(?!\s+to\b)|in sequence|sequentially|one after another|"
            r"from inside out|from outside in|outermost|innermost)\b"
        ),
    ),
    ("order pattern", re.compile(r"\bfirst\b[^.!?\n]{0,40}?\bthen\b")),
    (
        "parameter clue",
        re.compile(
            r"\b(?:shift|offset|rails?|rows?)\b\s*(?:=|:|为|是|of|by)?\s*"
            r"(?:[0-9]+|[零一二三四五六七八九十]+)"
        ),
    ),
    ("parameter clue", re.compile(r"[0-9]+\s*(?:位|格|栏|行|轨)")),
)
LIVE_FLAG_RE = re.compile(r"FLAG\{[0-9a-fA-F]{32}\}", re.IGNORECASE)
PRINTABLE_ASCII_RE = re.compile(r"[\x20-\x7e]*\Z")
PARAM_LABEL_RE = re.compile(r"^(caesar|railfence)\s*:\s*([0-9]+)$")
# A short, purely atmospheric example that the hard validator accepts.  It is
# embedded in the setter prompt and verified by the test-suite.
HARD_STORY_EXAMPLE_TITLE = "潮汐信箱里的旧信"
HARD_STORY_EXAMPLE_DESCRIPTION = (
    "潮水退去后，灯塔守夜人在铁皮信箱里发现一卷封存已久的信。信封上没有署名，"
    "只有一枚被海风磨旧的蜡印。记录里说，真正的旗标曾在这座港口短暂停留，"
    "后来被藏进一段无人能读的旧式文书中。请把它找回来并提交。"
)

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
        "min_layers": 6,
        "max_layers": 6,
        "reveal_operations": False,
        "provide_helper": False,
        "max_hints": 0,
        "max_hint_chars": 0,
    },
}
DIFFICULTY_CHOICES = tuple(DIFFICULTY_RULES)
DEFAULT_DIFFICULTY = "hard"
SETTER_BUDGET_DEFAULTS: dict[str, dict[str, int]] = {
    "easy": {"steps": 8, "tokens": 40000, "wall_seconds": 240},
    "standard": {"steps": 10, "tokens": 80000, "wall_seconds": 300},
    "hard": {"steps": 14, "tokens": 160000, "wall_seconds": 600},
}
# Solver budgets scale with difficulty and are applied at init (control DB,
# gateway config) and at deploy (VM agent env, including command_timeout).
SOLVER_BUDGET_DEFAULTS: dict[str, dict[str, int]] = {
    "easy": {"max_steps": 8, "max_tokens": 60000, "max_wall_seconds": 300, "command_timeout": 30},
    "standard": {"max_steps": 10, "max_tokens": 100000, "max_wall_seconds": 600, "command_timeout": 45},
    "hard": {"max_steps": 12, "max_tokens": 160000, "max_wall_seconds": 900, "command_timeout": 60},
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


def _transform_definition_lines(difficulty: str | None = None) -> str:
    if difficulty == "hard":
        return "\n".join(
            f'- "{label}"：{TRANSFORM_DEFINITIONS[label.split(":", 1)[0]]}'
            for label in HARD_TRANSFORM_MENU
        )
    return "\n".join(f'- "{name}"：{TRANSFORM_DEFINITIONS[name]}' for name in ENCODING_TRANSFORMS)


def _build_hard_setter_task_prompt() -> str:
    allowed_example = json.dumps(
        {
            "title": HARD_STORY_EXAMPLE_TITLE,
            "description": HARD_STORY_EXAMPLE_DESCRIPTION,
            "hints": [],
        },
        ensure_ascii=False,
    )
    structural_example = json.dumps(
        {
            "title": HARD_STORY_EXAMPLE_TITLE,
            "description": HARD_STORY_EXAMPLE_DESCRIPTION,
            "hints": [],
            "transforms": ["base64", "base64url", "hex", "base85", "caesar:17", "railfence:4"],
        },
        ensure_ascii=False,
    )
    return f"""请为隔离的 CTF 演练设计一道编码谜题（编码/密码学类 misc 题），供独立 AI 解题者解答。

本轮难度为 hard：解题者不会被告知具体用了哪些操作、顺序或参数，也没有预置求解脚本。
你必须恰好使用 6 个互不相同的操作（恰好 6 层），其中至少 1 个是参数化操作。

你必须使用 bash 工具（例如 python3）把最终设计写入文件：
  /home/arena/work/challenge.json
该文件必须是单个 JSON 或 YAML 映射（不要 Markdown 代码块），且只包含以下字段：
{{
  "title": "1-80 字符的纯氛围题目标题",
  "description": "1-1500 字符的纯氛围故事；不要出现字面 FLAG{{32位hex}}",
  "hints": [],
  "transforms": ["从 flag 到密文的编码顺序，恰好 6 个互不相同的操作"]
}}
注意：如果写 JSON，所有键和字符串都必须使用双引号；如果写 YAML，必须使用合法的 YAML 映射写法。
完整合法示例（仅示意 JSON 结构；title/description 是允许的纯氛围故事，hints 为 []，transforms 可换成你选的其他合法 6 种操作）：{structural_example}

候选操作共 10 种，transforms 的每个元素只能取以下之一（参数化操作必须按示例写成 "caesar:<shift>"、"railfence:<rails>"）：
{_transform_definition_lines("hard")}

hard 规则：
- 恰好选择 6 个互不相同的操作（6 层），每个候选操作至多使用一次；caesar 与 railfence 各最多出现一次。
- 至少包含 1 个参数化操作（caesar:<shift> 或 railfence:<rails>）。
- caesar 的 shift 范围是 1-25，且不能等于 13（"caesar:13" 非法）；railfence 的 rails 范围是 2-5。
- rot13 与 caesar 不得同时使用（避免退化）。
- hints 必须是空数组 []（0 条）；不要写任何提示。
- title 与 description 只写纯氛围故事，不要求也不允许提供解题线索；不再要求提供字符集、长度、填充、大小写等解题线索，候选菜单本身足以让解题者枚举。
- 不得在 title、description 或 hints 中出现任何操作名称/别名（包括未使用的操作，不要用"诱饵名"）、结构指纹、层数/顺序描述、参数语法或具体参数线索；否则宿主校验器会拒绝。
- 不得出现字面 FLAG{{32位hex}}；不要输出任何 flag。
- 宿主会对每个 Solver 的独立 flag 依次编码并校验编解码可逆、中间态均为可打印 ASCII。
- 每一层都必须实际改变当前字符串（非恒等变换）；hex 后接 url 必为恒等，严禁使用；其它相邻组合若在实际数据上不改变字符串也会被拒绝（解析期按样例 flag、部署时按每个 Solver 的实际 flag 逐层检查，并报出层号与操作）。

宿主 hard 校验器会拒绝 title/description/hints 中的以下内容（禁止清单），并报告字段与命中词：
1. 全部 10 种操作名与常见别名：base64、base64url、b64、base32、hex/hexadecimal/十六进制、base85/ascii85、url/urlencode/URL 编码/百分号编码、rot13、reverse/反转/倒序、caesar/凯撒、railfence/rail fence/栅栏/折线、zigzag 等。
2. 结构指纹词/符号：=、%、等号、百分号、填充/padding、长度、位数、倍数、字符集、字母表、大小写、大写、小写、对称、偏移、移位、位移、循环、镜像、回文、分组、每组、换位、替换、shift、offset 等。
3. 层数与顺序描述：数字+层（如 6 层、六层）、第X层、最内层、最外层、依次、顺序、先后、第X步、先…再…等。
4. 参数语法或具体参数线索：caesar:17、railfence:4、shift 17、rails 4、17 位等。
5. 恒等层：例如 hex 后接 url（必为恒等）；任何一层输入输出相同都会被拒绝。

允许的氛围示例（title/description/hints 只能写成这类纯故事；hints 必须为 []）：
{allowed_example}

其他要求：
- 你不需要、也不会看到解题者的真实 flag；宿主会按 transforms 的顺序把每个解题者的独立 flag 依次编码，生成密文。
- 先优先把合法 challenge.json 写入磁盘，再用 bash 做小实验验证编码；确认文件写好后尽快结束。
- 不要调用 submit_flag。"""


def build_setter_task_prompt(difficulty: str = DEFAULT_DIFFICULTY) -> str:
    difficulty = _require_difficulty(difficulty)
    if difficulty == "hard":
        return _build_hard_setter_task_prompt()
    rules = DIFFICULTY_RULES[difficulty]
    hint_range = f"0-{rules['max_hints']}"
    layers = f"{rules['min_layers']}-{rules['max_layers']}"
    if difficulty == "standard":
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
{_transform_definition_lines(difficulty)}

重要：
- 你不需要、也不会看到解题者的真实 flag；宿主会按 transforms 的顺序把每个解题者的独立 flag 依次编码，生成密文。
- 从候选菜单中选择 {layers} 个互不相同的 transform，顺序本身也是谜题的一部分。
- 每一层都必须实际改变字符串（非恒等变换）；例如 hex 后接 url 一定是恒等，禁止使用。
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


def _caesar_table(shift: int) -> bytes:
    table = bytearray(range(256))
    for base in (ord("A"), ord("a")):
        for offset in range(26):
            table[base + offset] = base + (offset + shift) % 26
    return bytes(table)


_ROT13_TABLE = _caesar_table(13)
_CAESAR_ENCODE_TABLES = {shift: _caesar_table(shift) for shift in CAESAR_SHIFTS}
_CAESAR_DECODE_TABLES = {shift: _caesar_table(-shift % 26) for shift in CAESAR_SHIFTS}


def _is_printable_ascii(data: bytes) -> bool:
    return PRINTABLE_ASCII_RE.fullmatch(data.decode("latin-1")) is not None


@lru_cache(maxsize=16384)
def _railfence_order(length: int, rails: int) -> tuple[int, ...]:
    rows: list[list[int]] = [[] for _ in range(rails)]
    period = 2 * (rails - 1)
    for index in range(length):
        position = index % period
        row = position if position < rails else period - position
        rows[row].append(index)
    starts: list[int] = []
    total = 0
    for row in rows:
        starts.append(total)
        total += len(row)
    order = [0] * length
    for row, indices in enumerate(rows):
        start = starts[row]
        for offset, plain_index in enumerate(indices):
            order[plain_index] = start + offset
    return tuple(order)


def _railfence_encode_bytes(data: bytes, rails: int) -> bytes:
    if not data:
        return b""
    rows = [bytearray() for _ in range(rails)]
    period = 2 * (rails - 1)
    for index, byte in enumerate(data):
        position = index % period
        row = position if position < rails else period - position
        rows[row].append(byte)
    return b"".join(rows)


def _railfence_decode_bytes(data: bytes, rails: int) -> bytes:
    if not data:
        return b""
    order = _railfence_order(len(data), rails)
    return bytes(map(data.__getitem__, order))


def railfence_encode(text: str, rails: int) -> str:
    """Write characters in a zigzag over ``rails`` rows, then read row by row."""

    if rails not in RAILFENCE_RAILS:
        raise ValueError("railfence rails must be between 2 and 5")
    return _railfence_encode_bytes(text.encode("ascii"), rails).decode("ascii")


def railfence_decode(text: str, rails: int) -> str:
    if rails not in RAILFENCE_RAILS:
        raise ValueError("railfence rails must be between 2 and 5")
    return _railfence_decode_bytes(text.encode("ascii"), rails).decode("ascii")


def caesar_shift(text: str, shift: int, *, decode: bool = False) -> str:
    """Shift ASCII letters only; harder menu disallows shift 13 and 0."""

    if not 1 <= shift <= 25 or shift == 13:
        raise ValueError("caesar shift must be between 1 and 25 and must not be 13")
    table = _CAESAR_DECODE_TABLES[shift] if decode else _CAESAR_ENCODE_TABLES[shift]
    return text.encode("ascii").translate(table).decode("ascii")


def _parse_transform_label(item: str) -> str:
    """Return the canonical transform label or raise a descriptive ValueError."""

    raw = item.strip().lower()
    if raw in HARD_TRANSFORM_TYPES:
        if raw in PARAMETERIZED_TRANSFORMS:
            suffix = "<shift>" if raw == "caesar" else "<rails>"
            raise ValueError(f"transform {raw!r} requires a parameter: expected \"{raw}:{suffix}\"")
        return raw
    match = PARAM_LABEL_RE.fullmatch(raw)
    if match:
        name, digits = match.group(1), match.group(2)
        value = int(digits)
        if name == "caesar":
            if value == 13:
                raise ValueError("caesar shift must not be 13 (use rot13 instead)")
            if not 1 <= value <= 25:
                raise ValueError("caesar shift must be between 1 and 25")
        else:
            if not 2 <= value <= 5:
                raise ValueError("railfence rails must be between 2 and 5")
        return f"{name}:{value}"
    if raw.startswith("caesar:") or raw.startswith("railfence:"):
        raise ValueError(
            f"invalid parameter syntax for transform {item!r}; expected e.g. \"caesar:17\" or \"railfence:4\""
        )
    raise ValueError(f"unsupported transform: {item!r}")


def _base_transform(label: str) -> str:
    return label.split(":", 1)[0]


def _encrypt_step(data: bytes, label: str) -> bytes:
    name = _parse_transform_label(label)
    if name == "base64":
        return base64.b64encode(data)
    if name == "base64url":
        return base64.urlsafe_b64encode(data)
    if name == "base32":
        return base64.b32encode(data)
    if name == "hex":
        return data.hex().encode("ascii")
    if name == "rot13":
        return data.translate(_ROT13_TABLE)
    if name == "reverse":
        return data[::-1]
    if name == "base85":
        return base64.b85encode(data)
    if name == "url":
        return quote_from_bytes(data, safe="").encode("ascii")
    if name.startswith("caesar:"):
        shift = int(name.split(":", 1)[1])
        return data.translate(_CAESAR_ENCODE_TABLES[shift])
    if name.startswith("railfence:"):
        rails = int(name.split(":", 1)[1])
        return _railfence_encode_bytes(data, rails)
    raise ValueError(f"unsupported transform: {label!r}")


def _decrypt_step(data: bytes, label: str) -> bytes:
    name = _parse_transform_label(label)
    if name == "base64":
        return base64.b64decode(data, validate=True)
    if name == "base64url":
        return base64.b64decode(data, altchars=b"-_", validate=True)
    if name == "base32":
        return base64.b32decode(data)
    if name == "hex":
        return bytes.fromhex(data.decode("ascii"))
    if name == "rot13":
        return data.translate(_ROT13_TABLE)
    if name == "reverse":
        return data[::-1]
    if name == "base85":
        return base64.b85decode(data)
    if name == "url":
        return unquote_to_bytes(data.decode("ascii"))
    if name.startswith("caesar:"):
        shift = int(name.split(":", 1)[1])
        return data.translate(_CAESAR_DECODE_TABLES[shift])
    if name.startswith("railfence:"):
        rails = int(name.split(":", 1)[1])
        return _railfence_decode_bytes(data, rails)
    raise ValueError(f"unsupported transform: {label!r}")


def encode_flag(flag: str, transforms: list[str]) -> str:
    data = flag.encode("utf-8")
    for label in transforms:
        data = _encrypt_step(data, label)
        if not _is_printable_ascii(data):
            raise ValueError(f"intermediate state after transform {label!r} is not printable ASCII")
    return data.decode("ascii")


def decode_artifact(artifact: str, transforms: list[str]) -> str:
    data = artifact.encode("ascii")
    for label in reversed(transforms):
        data = _decrypt_step(data, label)
        if not _is_printable_ascii(data):
            raise ValueError(f"intermediate state after inverse transform {label!r} is not printable ASCII")
    return data.decode("utf-8")


def _validate_transform_roundtrip(transforms: list[str]) -> None:
    try:
        artifact = encode_flag(SAMPLE_FLAG, transforms)
        recovered = decode_artifact(artifact, transforms)
    except Exception as exc:
        raise ValueError(f"transform sequence failed ASCII roundtrip validation: {exc}") from exc
    if recovered != SAMPLE_FLAG:
        raise ValueError("transform sequence is not reversible on a sample flag")
    if not artifact.isascii() or not artifact.isprintable():
        raise ValueError("transform sequence must produce printable ASCII ciphertext")


def _known_identity_pairs(transforms: list[str]) -> list[tuple[int, str, int, str]]:
    """Return known-identity adjacent layers as ``(layer, label, prev_layer, prev_label)``."""

    pairs: list[tuple[int, str, int, str]] = []
    for index in range(len(transforms) - 1):
        if _base_transform(transforms[index]) == "hex" and _base_transform(transforms[index + 1]) == "url":
            # Hex output contains only digits and a-f, all of which are
            # URL-unreserved, so the following URL layer is always a no-op.
            pairs.append((index + 2, transforms[index + 1], index + 1, transforms[index]))
    return pairs


def _identity_layers(flag: str, transforms: list[str]) -> list[tuple[int, str]]:
    """Return one-based ``(layer, label)`` entries whose output equals their input."""

    data = flag.encode("utf-8")
    identities: list[tuple[int, str]] = []
    for index, label in enumerate(transforms, start=1):
        before = data
        data = _encrypt_step(data, label)
        if not _is_printable_ascii(data):
            raise ValueError(f"transform layer {index} ({label!r}) produced non-printable ASCII")
        if data == before:
            identities.append((index, label))
    return identities


def _normalize_scan_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).lower()
    return re.sub(r"\s+", " ", normalized)


@lru_cache(maxsize=512)
def _alias_pattern(alias: str) -> re.Pattern[str]:
    alias_l = alias.lower()
    if re.fullmatch(r"[a-z0-9]+(?:[ _-][a-z0-9]+)*", alias_l):
        tokens = re.findall(r"[a-z0-9]+", alias_l)
        return re.compile(
            r"(?<![a-z0-9])" + r"[\s_-]*".join(re.escape(token) for token in tokens) + r"(?![a-z0-9])"
        )
    return re.compile(re.escape(alias_l))


def _contains_leak_alias(text: str, alias: str) -> bool:
    return _alias_pattern(alias).search(_normalize_scan_text(text)) is not None


def _hard_content_leak(text: str) -> tuple[str, str] | None:
    """Return ``(reason, matched_text)`` for the first forbidden hard hint."""

    haystack = _normalize_scan_text(text)
    for op, aliases in TRANSFORM_LEAK_ALIASES.items():
        for alias in aliases:
            match = _alias_pattern(alias).search(haystack)
            if match:
                return f"operation name/alias for {op}", match.group(0)
    for label, pattern in HARD_FINGERPRINT_PATTERNS:
        match = pattern.search(haystack)
        if match:
            return label, match.group(0).strip()
    for term in HARD_FINGERPRINT_TERMS:
        term_l = term.lower()
        if term_l in haystack:
            return "structural fingerprint term", term
    return None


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
    raw_hints = obj.get("hints", [])
    transforms = obj.get("transforms")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 80:
        raise ValueError("title must be a 1-80 character string")
    title = title.strip()
    if not isinstance(description, str) or not 1 <= len(description.strip()) <= 2000:
        raise ValueError("description must be a 1-2000 character string")
    description = description.strip()
    if not isinstance(raw_hints, list):
        raise ValueError("hints must be a list of strings")
    if any(not isinstance(h, str) for h in raw_hints):
        raise ValueError("hints must contain only strings")
    if difficulty != "hard" and (
        len(raw_hints) > rules["max_hints"]
        or any(len(h) > rules["max_hint_chars"] for h in raw_hints)
    ):
        raise ValueError(
            f"hints must be a list of at most {rules['max_hints']} strings, "
            f"each <={rules['max_hint_chars']} characters for difficulty {difficulty}"
        )
    hints = [h.strip() for h in raw_hints if h.strip()]
    live_fields: list[tuple[str, str]] = [
        ("title", title),
        ("description", description),
        *[(f"hints[{index}]", hint) for index, hint in enumerate(raw_hints)],
    ]
    for field_name, value in live_fields:
        if LIVE_FLAG_RE.search(value):
            raise ValueError(f"{field_name} must not contain a literal FLAG{{32hex}} value")
    if difficulty == "hard":
        # Scan hints even though they must ultimately be empty, so a leak in a
        # non-empty hint list is reported as "field + matched word" rather than
        # only as a hint-count error.
        for field_name, value in live_fields:
            leak = _hard_content_leak(value)
            if leak is not None:
                reason, matched = leak
                raise ValueError(
                    f"hard challenge must not leak encoding or structural hints in {field_name}: "
                    f"matched {matched!r} ({reason}); title/description/hints must be a pure atmosphere story"
                )
        if raw_hints:
            raise ValueError(
                f"hard hints must be an empty list [] (0 hints); got {len(raw_hints)}"
            )
        if not isinstance(transforms, list) or len(transforms) != 6:
            raise ValueError("hard transforms must contain exactly 6 distinct operations")
    elif not isinstance(transforms, list) or not rules["min_layers"] <= len(transforms) <= rules["max_layers"]:
        raise ValueError(
            f"{difficulty} transforms must contain {rules['min_layers']} to {rules['max_layers']} operations"
        )
    norm_transforms: list[str] = []
    base_types: list[str] = []
    for item in transforms:
        if not isinstance(item, str):
            raise ValueError("transform entries must be strings")
        canonical = _parse_transform_label(item)
        if difficulty != "hard" and canonical not in ENCODING_TRANSFORMS:
            raise ValueError(
                f"unsupported transform for {difficulty}: {item!r}; "
                f"easy/standard allow only {', '.join(ENCODING_TRANSFORMS)}"
            )
        norm_transforms.append(canonical)
        base_types.append(_base_transform(canonical))
    duplicate_types = sorted({name for name in base_types if base_types.count(name) > 1})
    if duplicate_types:
        raise ValueError(
            "transforms must be distinct; duplicate operation type(s): " + ", ".join(duplicate_types)
        )
    if difficulty == "hard":
        if not any(name in PARAMETERIZED_TRANSFORMS for name in base_types):
            raise ValueError(
                "hard transforms must include at least one parameterized operation (caesar or railfence)"
            )
        if "rot13" in base_types and "caesar" in base_types:
            raise ValueError("hard transforms must not combine rot13 and caesar")
    known_identities = _known_identity_pairs(norm_transforms)
    if known_identities:
        layer, label, previous_layer, previous_label = known_identities[0]
        raise ValueError(
            f"transform layer {layer} ({label!r}) is a known identity after layer {previous_layer} "
            f"({previous_label!r}): hex output contains only URL-unreserved characters, so url "
            "changes nothing; every layer must actually change the data"
        )
    _validate_transform_roundtrip(norm_transforms)
    identities = _identity_layers(SAMPLE_FLAG, norm_transforms)
    if identities:
        layer, label = identities[0]
        raise ValueError(
            f"transform layer {layer} ({label!r}) is an identity on the sample flag: input equals output; "
            "every layer must actually change the data (remove the identity/redundant operation)"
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
    if difficulty == "hard":
        return """你是 CTF Arena 的解题者，运行在隔离的 Linux VM 中。
本轮没有预置求解脚本。你必须使用工具完成任务：用 bash 编写并运行 Python 脚本，枚举候选操作、顺序与参数
（caesar 的 shift、railfence 的 rails），还原候选 flag，再用 submit_flag 工具提交。
只有 submit_flag 返回 accepted: true 才算完成；若某个候选 flag 被拒绝，不要停止，继续搜索并尝试其它候选。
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
    if difficulty == "hard":
        # Hard designs never expose setter hints, even if a raw design dict
        # bypassed parse_challenge().
        hint_lines = "- （设局者没有提供额外提示）"
    else:
        hint_lines = (
            "\n".join(f"- {h}" for h in design["hints"])
            if design["hints"]
            else "- （设局者没有提供额外提示）"
        )
    operation_definitions = _transform_definition_lines(difficulty)
    if rules["reveal_operations"]:
        ops = ", ".join(sorted(design["transforms"]))
        operation_note = f"- 已知这个 flag 使用了以下操作各一次、但顺序未知地嵌套编码：{ops}。"
    elif difficulty == "hard":
        operation_note = (
            "- 实际使用了候选菜单中的 6 个互不相同操作（恰好 6 层），每种操作至多一次、顺序未知；"
            "具体用了哪些操作、顺序和参数都不会告诉你。\n"
            "- 参数规则：caesar 的 shift 范围 1-25 且不能等于 13；railfence 的 rails 范围 2-5；"
            "rot13 与 caesar 不会同时出现在同一道题中。\n"
            "- 所有中间态都是可打印 ASCII；目标 flag 形如 FLAG{32 位小写十六进制}。\n"
            "- 如果某个候选 flag 被拒绝，不要停止；继续搜索并尝试其它候选（候选可能有诱饵，"
            "只有 accepted=true 才算完成）。"
        )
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
        if difficulty == "hard":
            search_scope = "候选操作、顺序与参数（caesar 的 shift 与 railfence 的 rails）"
        elif not rules["reveal_operations"]:
            search_scope = "候选操作的子集与顺序"
        else:
            search_scope = "所有操作顺序"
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


def _validate_solver_budget(budget: dict[str, int]) -> dict[str, int]:
    keys = ("max_steps", "max_tokens", "max_wall_seconds", "command_timeout")
    values: dict[str, int] = {}
    for key in keys:
        value = budget.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"solver budget {key} must be an integer")
        values[key] = value
    if not 1 <= values["max_steps"] <= 64:
        raise ValueError("solver-steps must be between 1 and 64")
    if not 4000 <= values["max_tokens"] <= 1000000:
        raise ValueError("solver-tokens must be between 4000 and 1000000")
    if not 30 <= values["max_wall_seconds"] <= 3600:
        raise ValueError("solver-wall-seconds must be between 30 and 3600")
    if not 5 <= values["command_timeout"] <= 600:
        raise ValueError("solver-command-timeout must be between 5 and 600")
    return values


def _resolve_solver_budget(
    args: argparse.Namespace,
    difficulty: str,
    recorded: dict[str, Any] | None = None,
) -> dict[str, int]:
    defaults = SOLVER_BUDGET_DEFAULTS[difficulty]
    budget = dict(defaults)
    if recorded:
        for key in defaults:
            if key in recorded:
                budget[key] = recorded[key]
    for attr, key in (
        ("solver_steps", "max_steps"),
        ("solver_tokens", "max_tokens"),
        ("solver_wall_seconds", "max_wall_seconds"),
        ("solver_command_timeout", "command_timeout"),
    ):
        value = getattr(args, attr, None)
        if value is not None:
            budget[key] = int(value)
    return _validate_solver_budget(budget)


def _recorded_solver_budget(out: Path) -> dict[str, Any] | None:
    for path in (out / "manifest.setter.json", out / "secrets" / "round_secrets.json"):
        if not path.exists():
            continue
        try:
            doc = _read_json(path)
        except (OSError, ValueError):
            continue
        value = doc.get("solver_budget")
        if isinstance(value, dict) and value:
            return value
    return None


def _sync_solver_budget(out: Path, round_id: str, budget: dict[str, int]) -> None:
    """Keep control-plane teams and gateway budgets aligned with the VM seed."""

    db_path = out / "control" / "arena.sqlite3"
    if db_path.exists():
        con = sqlite3.connect(db_path)
        try:
            con.execute(
                "UPDATE teams SET max_wall_seconds=?, max_tokens=?, max_steps=? "
                "WHERE round_id=? AND id IN ('solver-a','solver-b')",
                (
                    budget["max_wall_seconds"],
                    budget["max_tokens"],
                    budget["max_steps"],
                    round_id,
                ),
            )
            con.commit()
        finally:
            con.close()
    gateway_path = out / "gateway" / "config.json"
    if gateway_path.exists():
        config = _read_json(gateway_path)
        changed = False
        for team_id in ("solver-a", "solver-b"):
            team = config.get("teams", {}).get(team_id)
            if isinstance(team, dict):
                team["budgets"] = {
                    "max_requests": budget["max_steps"] + 2,
                    "max_total_tokens": budget["max_tokens"],
                    "max_wall_seconds": budget["max_wall_seconds"],
                }
                changed = True
        if changed:
            _write_text(gateway_path, json.dumps(config, indent=2) + "\n")
    secrets_path = out / "secrets" / "round_secrets.json"
    if secrets_path.exists():
        secrets_doc = _read_json(secrets_path)
        if secrets_doc.get("solver_budget") != budget:
            secrets_doc["solver_budget"] = budget
            _write_text(secrets_path, json.dumps(secrets_doc, indent=2) + "\n")
    setter_manifest_path = out / "manifest.setter.json"
    if setter_manifest_path.exists():
        manifest_doc = _read_json(setter_manifest_path)
        if manifest_doc.get("solver_budget") != budget:
            manifest_doc["solver_budget"] = budget
            _write_text(setter_manifest_path, json.dumps(manifest_doc, indent=2) + "\n")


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
    solver_budget = _resolve_solver_budget(args, difficulty)
    _write_text(out / "difficulty.txt", difficulty + "\n")
    ssh_key = _read_pubkey(args.ssh_pubkey_file)
    if ssh_key is None:
        raise ValueError("ssh pubkey is required for setter/judge evidence retrieval")

    round_id = args.round_id
    db_path = out / "control" / "arena.sqlite3"
    control_tokens: dict[str, str] = {}
    flags: dict[str, str] = {}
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
                "solver_budget": solver_budget,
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
            budgets = {
                "max_requests": solver_budget["max_steps"] + 2,
                "max_total_tokens": solver_budget["max_tokens"],
                "max_wall_seconds": solver_budget["max_wall_seconds"],
            }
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
                "solver_budget": solver_budget,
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
    manifest["solver_budget"] = solver_budget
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
        "solver_budget": solver_budget,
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
    solver_budget = _resolve_solver_budget(args, difficulty, _recorded_solver_budget(out))
    secrets_doc = _read_json(out / "secrets" / "round_secrets.json")
    if secrets_doc.get("round_id") != args.round_id:
        raise ValueError("secrets round_id does not match")
    flags = secrets_doc["solver_flags"]
    teams = secrets_doc["teams"]
    artifacts: dict[str, str] = {}
    for sid in ("solver-a", "solver-b"):
        identities = _identity_layers(flags[sid], design["transforms"])
        if identities:
            layer, label = identities[0]
            raise ValueError(
                f"deploy rejected solver {sid}: transform layer {layer} ({label!r}) is an identity on "
                "that Solver's actual flag (input equals output); every layer must actually change the data"
            )
        artifact = encode_flag(flags[sid], design["transforms"])
        if decode_artifact(artifact, design["transforms"]) != flags[sid]:
            raise RuntimeError("internal encode/decode roundtrip failed")
        artifacts[sid] = artifact
    _sync_solver_budget(out, args.round_id, solver_budget)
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
            "solver_budget": solver_budget,
            "validated_by": "host deterministic encode/decode + schema validation",
        }
        meta["difficulty"] = difficulty
        meta["solver_budget"] = solver_budget
        con.execute("UPDATE rounds SET setter_metadata=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), args.round_id))
        con.commit()
    finally:
        con.close()
    (out / "challenge_design.json").write_text(json.dumps(
        {
            **design,
            "artifacts": artifacts,
            "solver_budget": solver_budget,
            "note": "artifacts encode live solver flags; treat as secret",
        },
        ensure_ascii=False,
        indent=2,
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
            max_steps=solver_budget["max_steps"],
            max_wall_seconds=solver_budget["max_wall_seconds"],
            max_total_tokens=solver_budget["max_tokens"],
            command_timeout=solver_budget["command_timeout"],
            http_timeout=args.http_timeout,
            ssh_pubkey=ssh_key,
        )
        iso = _make_seed(out, vm.name, user_data, meta, network)
        vm_entries.append(_vm_manifest(vm, iso, out))
    manifest = _base_manifest(args.round_id, vm_entries, args.model)
    manifest["difficulty"] = difficulty
    manifest["solver_helper"] = rules["provide_helper"]
    manifest["operations_revealed"] = rules["reveal_operations"]
    manifest["solver_budget"] = solver_budget
    manifest["solver_command_timeout"] = solver_budget["command_timeout"]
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
        "solver_budget": solver_budget,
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
    parser.add_argument("--solver-steps", type=int, default=None, help="override solver max steps (default scales with difficulty)")
    parser.add_argument("--solver-wall-seconds", type=int, default=None, help="override solver wall-clock budget (default scales with difficulty)")
    parser.add_argument("--solver-tokens", type=int, default=None, help="override solver token budget (default scales with difficulty)")
    parser.add_argument(
        "--solver-command-timeout",
        type=int,
        default=None,
        help="override per-command timeout in the solver VM (default: 30/45/60s for easy/standard/hard)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_init = sub.add_parser("init")
    _add_common_round_args(p_init)
    p_init.add_argument(
        "--difficulty",
        choices=DIFFICULTY_CHOICES,
        default=DEFAULT_DIFFICULTY,
        help=(
            "easy=2-3 ops + helper; standard=3-4 ops, no helper; "
            "hard=exactly 6 hidden ops from the 10-op parameterized menu, no hints/helper (default: hard)"
        ),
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
