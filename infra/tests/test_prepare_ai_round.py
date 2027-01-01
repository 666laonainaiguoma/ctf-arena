from __future__ import annotations

import base64
import json
import random
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
INFRA = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(INFRA)):
    if path not in sys.path:
        sys.path.insert(0, path)

import hard_solver as hs  # noqa: E402
import prepare_ai_round as ai  # noqa: E402


FAKE_SSH_PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDummyTestPublicKeyOnly test@example"
FLAG = "FLAG{" + "0123456789abcdef" * 2 + "}"
HARD_TRANSFORMS = ["base64", "base64url", "hex", "base85", "caesar:17", "railfence:4"]
# A design that deliberately does not use base64, url, rot13 or reverse, so
# naming those in the story is a decoy leak and must still be rejected.
DECOY_DESIGN_TRANSFORMS = ["base64url", "base32", "hex", "base85", "caesar:17", "railfence:4"]


def hard_design(transforms=None, *, description=None, hints=None, title=None):
    return {
        "title": ai.HARD_STORY_EXAMPLE_TITLE if title is None else title,
        "description": ai.HARD_STORY_EXAMPLE_DESCRIPTION if description is None else description,
        "hints": [] if hints is None else hints,
        "transforms": list(HARD_TRANSFORMS if transforms is None else transforms),
    }


def linear_design(transforms, *, description="一段由多层包装封存的旧记录，请还原其中的旗标。", hints=None, title="旧港口的记录"):
    return {
        "title": title,
        "description": description,
        "hints": [] if hints is None else hints,
        "transforms": list(transforms),
    }


def dump(design) -> str:
    return json.dumps(design, ensure_ascii=False)


def parse(design, difficulty="hard"):
    return ai.parse_challenge(dump(design), difficulty=difficulty)


class TransformTests(unittest.TestCase):
    def test_basic_transforms_roundtrip(self) -> None:
        for op in ai.ENCODING_TRANSFORMS:
            artifact = ai.encode_flag(FLAG, [op])
            self.assertEqual(ai.decode_artifact(artifact, [op]), FLAG, op)
            self.assertTrue(artifact.isascii(), op)
            self.assertTrue(artifact.isprintable(), op)
        for order in (
            ["base64", "base32", "hex", "rot13", "reverse"],
            ["base85", "url", "rot13", "reverse"],
            ["url", "base64", "reverse", "base85", "hex"],
        ):
            artifact = ai.encode_flag(FLAG, order)
            self.assertEqual(ai.decode_artifact(artifact, order), FLAG, order)
            self.assertTrue(artifact.isascii(), order)

    def test_hard_only_transforms_roundtrip(self) -> None:
        for op in ("base64url", "caesar:1", "caesar:25", "railfence:2", "railfence:5"):
            artifact = ai.encode_flag(FLAG, [op])
            self.assertEqual(ai.decode_artifact(artifact, [op]), FLAG, op)
            self.assertTrue(artifact.isascii(), op)
            self.assertTrue(artifact.isprintable(), op)
        for order in (
            ["base64url", "caesar:17", "railfence:4", "base64", "hex", "base85"],
            ["railfence:5", "caesar:25", "base32", "url", "base64url", "reverse"],
            ["caesar:1", "base64", "base32", "hex", "base85", "url"],
        ):
            artifact = ai.encode_flag(FLAG, order)
            self.assertEqual(ai.decode_artifact(artifact, order), FLAG, order)
            self.assertTrue(artifact.isascii(), order)
            self.assertTrue(artifact.isprintable(), order)

    def test_railfence_matches_classic_vector_and_inverts(self) -> None:
        plain = "WEAREDISCOVEREDFLEEATONCE"
        cipher = "WECRLTEERDSOEEFEAOCAIVDEN"
        self.assertEqual(ai.railfence_encode(plain, 3), cipher)
        self.assertEqual(ai.railfence_decode(cipher, 3), plain)
        for rails in ai.RAILFENCE_RAILS:
            for sample in ("A", "AB", "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "Flag{0123-xyz}", "x"):
                encoded = ai.railfence_encode(sample, rails)
                self.assertEqual(ai.railfence_decode(encoded, rails), sample, (rails, sample))
                self.assertEqual(len(encoded), len(sample))

    def test_caesar_shifts_ascii_letters_only(self) -> None:
        self.assertEqual(ai.caesar_shift("Az-9{FLAG}", 1), "Ba-9{GMBH}")
        self.assertEqual(ai.caesar_shift("Ba-9{GMBH}", 1, decode=True), "Az-9{FLAG}")
        for shift in ai.CAESAR_SHIFTS:
            encoded = ai.caesar_shift("FLAG{0123456789abcdef}", shift)
            self.assertEqual(ai.caesar_shift(encoded, shift, decode=True), "FLAG{0123456789abcdef}")
        for bad in (0, 13, 26, -1):
            with self.assertRaises(ValueError):
                ai.caesar_shift("abc", bad)

    def test_base64url_uses_urlsafe_alphabet_and_padding(self) -> None:
        artifact = ai.encode_flag(FLAG, ["base64url"])
        expected = base64.urlsafe_b64encode(FLAG.encode("ascii")).decode("ascii")
        self.assertEqual(artifact, expected)
        self.assertIn("=", artifact)
        raw = b"\xfb\xff\xfe\xff"
        encoded = ai._encrypt_step(raw, "base64url")
        self.assertTrue(b"-" in encoded or b"_" in encoded)
        self.assertNotIn(b"+", encoded)
        self.assertNotIn(b"/", encoded)
        self.assertEqual(ai._decrypt_step(encoded, "base64url"), raw)
        self.assertEqual(ai._decrypt_step(b"-__-_w==", "base64url"), raw)

    def test_every_intermediate_state_is_printable_ascii(self) -> None:
        designs = (
            HARD_TRANSFORMS,
            ["railfence:5", "caesar:25", "base32", "url", "base64url", "reverse"],
            ["caesar:1", "base64", "base32", "hex", "base85", "url"],
        )
        for transforms in designs:
            data = FLAG.encode("ascii")
            for label in transforms:
                data = ai._encrypt_step(data, label)
                self.assertTrue(data.isascii(), (transforms, label))
                self.assertTrue(all(0x20 <= byte <= 0x7E for byte in data), (transforms, label))
            for label in reversed(transforms):
                data = ai._decrypt_step(data, label)
                self.assertTrue(data.isascii(), (transforms, label))
                self.assertTrue(all(0x20 <= byte <= 0x7E for byte in data), (transforms, label))
            self.assertEqual(data.decode("ascii"), FLAG)

    def test_helper_script_supports_basic_operations(self) -> None:
        transforms = ["base85", "url", "rot13", "reverse"]
        artifact = ai.encode_flag(FLAG, transforms)
        script = ai.build_solver_helper(artifact, transforms)
        with tempfile.TemporaryDirectory(prefix="arena-helper-") as tmp:
            path = Path(tmp) / "solve_encoding.py"
            path.write_text(script, encoding="utf-8")
            result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), FLAG)


class DifficultyValidationTests(unittest.TestCase):
    def test_easy_and_standard_keep_public_basic_menu_and_layer_ranges(self) -> None:
        self.assertEqual(parse(linear_design(["base64", "hex"]), "easy")["difficulty"], "easy")
        self.assertEqual(
            parse(linear_design(["base64", "hex", "rot13"]), "easy")["transforms"],
            ["base64", "hex", "rot13"],
        )
        with self.assertRaises(ValueError):
            parse(linear_design(["base64", "hex", "rot13", "reverse"]), "easy")

        self.assertEqual(len(parse(linear_design(["base64", "hex", "rot13"]), "standard")["transforms"]), 3)
        with self.assertRaises(ValueError):
            parse(linear_design(["base64", "hex"]), "standard")
        with self.assertRaises(ValueError):
            parse(linear_design(["base64", "hex", "rot13", "reverse", "base85"]), "standard")
        for labels, difficulty in (
            (["base64url", "hex", "rot13"], "easy"),
            (["caesar:17", "hex", "rot13"], "easy"),
            (["railfence:4", "hex", "rot13"], "standard"),
        ):
            with self.assertRaises(ValueError):
                parse(linear_design(labels), difficulty)

        # Easy/standard reveal the operation set, so technical words are allowed.
        easy = linear_design(
            ["base64", "hex"],
            description="这里使用 base64 和 hex；注意长度、字符集和填充。",
            hints=["观察大小写和等号。"],
        )
        self.assertEqual(parse(easy, "easy")["transforms"], ["base64", "hex"])

    def test_hard_accepts_valid_six_layer_designs(self) -> None:
        for transforms in (
            HARD_TRANSFORMS,
            ["caesar:1", "base64", "base32", "hex", "base85", "url"],
            ["rot13", "base32", "railfence:3", "base64", "hex", "base85"],
            ["base64", "base32", "hex", "base85", "caesar:25", "railfence:5"],
            ["railfence:2", "caesar:24", "base64", "base64url", "base85", "reverse"],
        ):
            parsed = parse(hard_design(transforms))
            self.assertEqual(parsed["difficulty"], "hard")
            self.assertEqual(parsed["transforms"], transforms)
            self.assertEqual(parsed["hints"], [])

    def test_hard_layer_count_parameterization_and_conflicts(self) -> None:
        with self.assertRaises(ValueError):
            parse(hard_design(["base64", "base64url", "hex", "base85", "caesar:17"]))
        with self.assertRaises(ValueError):
            parse(
                hard_design(
                    ["base64", "base64url", "hex", "base85", "url", "caesar:17", "railfence:4"]
                )
            )
        # Six distinct operations but no parameterized operation.
        with self.assertRaises(ValueError):
            parse(hard_design(["base64", "base64url", "base32", "hex", "base85", "url"]))
        with self.assertRaises(ValueError):
            parse(hard_design(["base64", "base64url", "base32", "hex", "base85", "rot13"]))
        # rot13 and caesar are mutually exclusive even with a valid shift.
        with self.assertRaises(ValueError) as ctx:
            parse(
                hard_design(
                    ["base64", "base32", "hex", "base85", "caesar:17", "rot13"]
                )
            )
        self.assertIn("rot13", str(ctx.exception))
        self.assertIn("caesar", str(ctx.exception))
        # Duplicate operation types are rejected, including different parameters.
        for transforms in (
            ["base64", "base64", "base32", "hex", "caesar:17", "railfence:4"],
            ["base64", "base32", "hex", "base85", "caesar:17", "caesar:18"],
            ["base64", "base32", "hex", "base85", "railfence:2", "railfence:4"],
        ):
            with self.assertRaises(ValueError) as ctx:
                parse(hard_design(transforms))
            self.assertIn("distinct", str(ctx.exception))

    def test_invalid_parameter_syntax_and_ranges_are_rejected(self) -> None:
        other_five = ["base64", "base64url", "base32", "hex", "base85"]
        bad_values = [
            "caesar",
            "caesar:0",
            "caesar:13",
            "caesar:26",
            "caesar:-1",
            "caesar:abc",
            "caesar:17:2",
            "railfence",
            "railfence:1",
            "railfence:6",
            "railfence:abc",
            "railfence:4:2",
            "rot47",
            "base64url:1",
        ]
        for bad in bad_values:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse(hard_design([*other_five, bad]))
        # Leading zeroes are accepted and canonicalized instead of leaking into
        # the transform list.
        parsed = parse(hard_design([*other_five, "caesar:017"]))
        self.assertEqual(parsed["transforms"][-1], "caesar:17")
        parsed = parse(hard_design([*other_five, "railfence:04"]))
        self.assertEqual(parsed["transforms"][-1], "railfence:4")

    def test_hard_rejects_old_five_layer_round5_style_design(self) -> None:
        old = linear_design(
            ["rot13", "base64", "reverse", "base85", "url"],
            description="注意 % 后接两位大写十六进制，以及末尾的等号填充。",
            hints=["观察填充与长度。"],
        )
        with self.assertRaises(ValueError):
            parse(old)
        # The same transforms without the leaky text still fail the new fixed
        # six-layer rule; old artifacts are not required to revalidate.
        with self.assertRaises(ValueError):
            parse(linear_design(["rot13", "base64", "reverse", "base85", "url"]))

    def test_identity_layers_are_rejected_at_parse_time(self) -> None:
        # Known adjacent identity: hex output is entirely URL-unreserved, so a
        # following url layer always changes nothing.
        with self.assertRaises(ValueError) as ctx:
            parse(hard_design(["caesar:17", "base64", "base32", "hex", "url", "railfence:4"]))
        message = str(ctx.exception)
        self.assertIn("layer 5", message)
        self.assertIn("url", message)
        self.assertIn("hex", message)

        # A non-adjacent identity chain is caught by running the sample flag
        # through every layer (hex -> reverse -> url still leaves data unchanged).
        with self.assertRaises(ValueError) as ctx:
            parse(hard_design(["base64", "base32", "hex", "reverse", "url", "caesar:17"]))
        message = str(ctx.exception)
        self.assertIn("layer 5", message)
        self.assertIn("url", message)
        self.assertIn("identity", message)

        # The non-identity rule is a general per-layer invariant, including
        # easy/standard designs; hex -> url is never a useful layer there either.
        with self.assertRaises(ValueError) as ctx:
            parse(linear_design(["hex", "url"]), "easy")
        self.assertIn("layer 2", str(ctx.exception))
        self.assertIn("url", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            parse(linear_design(["hex", "reverse", "url"]), "standard")
        self.assertIn("layer 3", str(ctx.exception))
        self.assertIn("url", str(ctx.exception))

        # Direct helper checks.
        self.assertEqual(ai._identity_layers("ABBA", ["reverse"]), [(1, "reverse")])
        self.assertEqual(ai._identity_layers(FLAG, ["hex", "url"]), [(2, "url")])
        self.assertEqual(ai._identity_layers(FLAG, ["base64", "hex"]), [])

    def test_hard_hints_must_be_empty_and_leaks_are_reported_with_field(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            parse(hard_design(hints=["普通提示"]))
        self.assertIn("hints", str(ctx.exception))
        self.assertIn("empty", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            parse(hard_design(hints=["这里用了 base64"]))
        self.assertIn("hints[0]", str(ctx.exception))
        self.assertIn("base64", str(ctx.exception))
        with self.assertRaises(ValueError):
            parse(hard_design(hints=[""]))
        # Hints remain allowed (and capped) for easy/standard.
        for difficulty, count in (("easy", 3), ("standard", 3)):
            design = linear_design(["base64", "hex", "rot13"][: 2 if difficulty == "easy" else 3], hints=["一", "二", "三"])
            self.assertEqual(len(parse(design, difficulty)["hints"]), count)
            with self.assertRaises(ValueError):
                parse(linear_design(design["transforms"], hints=["一", "二", "三", "四"]), difficulty)

    def test_literal_flags_are_rejected_in_title_description_and_hints(self) -> None:
        for field, value in (
            ("title", FLAG),
            ("description", f"请提交 {FLAG}"),
        ):
            design = hard_design()
            design[field] = value
            with self.assertRaises(ValueError) as ctx:
                parse(design)
            self.assertIn(field, str(ctx.exception))
            self.assertIn("literal FLAG", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            parse(hard_design(hints=[f"答案就是 {FLAG}"]))
        self.assertIn("hints[0]", str(ctx.exception))
        self.assertIn("literal FLAG", str(ctx.exception))

    def test_hard_rejects_every_operation_name_and_alias_including_decoys(self) -> None:
        base = hard_design(DECOY_DESIGN_TRANSFORMS)
        cases = [
            ("base64", "base64"),
            ("base64url", "base64url"),
            ("base32", "base32"),
            ("hex", "hex"),
            ("base85", "base85"),
            ("url", "URL 编码"),
            ("rot13", "ROT13"),
            ("reverse", "反转"),
            ("caesar", "凯撒"),
            ("railfence", "栅栏"),
            ("base64url", "b64"),
            ("hex", "十六进制"),
            ("url", "百分号编码"),
            ("railfence", "rail fence"),
            ("base85", "ASCII85"),
            ("railfence", "zigzag"),
        ]
        for expected_reason, alias in cases:
            with self.subTest(alias=alias):
                design = dict(base)
                design["description"] = f"旧信里提到了 {alias} 这个词。"
                with self.assertRaises(ValueError) as ctx:
                    parse(design)
                message = str(ctx.exception)
                self.assertIn("description", message)
                expected = {
                    "URL 编码": "url",
                    "ROT13": "rot13",
                    "凯撒": "凯撒",
                    "栅栏": "栅栏",
                    "rail fence": "rail fence",
                    "ASCII85": "ascii85",
                }.get(alias, alias.lower())
                self.assertIn(expected, message)

    def test_hard_rejects_structural_fingerprints_and_order_patterns(self) -> None:
        base = hard_design(DECOY_DESIGN_TRANSFORMS)
        cases = [
            ("这段记录里有等号。", "等号"),
            ("看起来像 = 的记号。", "="),
            ("这里出现了百分号。", "百分号"),
            ("有 % 符号。", "%"),
            ("注意末尾的填充。", "填充"),
            ("padding is visible", "padding"),
            ("不同的长度。", "长度"),
            ("位数不对。", "位数"),
            ("5 的倍数。", "倍数"),
            ("字符集变化。", "字符集"),
            ("字母表变化。", "字母表"),
            ("大小写不同。", "大小写"),
            ("大写字母。", "大写"),
            ("小写字母。", "小写"),
            ("对称结构。", "对称"),
            ("发生了偏移。", "偏移"),
            ("位置移位。", "移位"),
            ("位移变化。", "位移"),
            ("循环出现。", "循环"),
            ("镜像文字。", "镜像"),
            ("回文结构。", "回文"),
            ("分组处理。", "分组"),
            ("每组三个。", "每组"),
            ("换位思考。", "换位"),
            ("替换字符。", "替换"),
            ("十六进制格式。", "十六进制"),
            ("6 层包装。", "6 层"),
            ("六层封印。", "六层"),
            ("第 3 层。", "第 3 层"),
            ("最内层。", "最内层"),
            ("最外层。", "最外层"),
            ("请依次处理。", "依次"),
            ("按顺序处理。", "顺序"),
            ("先后处理。", "先后"),
            ("先做这个，再做那个。", "先做这个"),
            ("第一步先做。", "第一步"),
            ("六步完成。", "六步"),
            ("shift=17", "shift=17"),
            ("offset 5", "offset 5"),
            ("rails 4", "rails"),
            ("4 行排列", "4 行"),
            ("17 位字母", "17 位"),
            ("six layers", "six layers"),
            ("first layer", "first layer"),
            ("in order", "in order"),
            ("first do this then that", "first do this then"),
        ]
        for sample, expected in cases:
            with self.subTest(sample=sample):
                design = dict(base)
                design["description"] = sample
                with self.assertRaises(ValueError) as ctx:
                    parse(design)
                message = str(ctx.exception)
                self.assertIn("description", message)
                self.assertIn(expected, message)

    def test_hard_rejects_fingerprints_in_title_and_reports_title_field(self) -> None:
        design = hard_design(title="填充之谜")
        with self.assertRaises(ValueError) as ctx:
            parse(design)
        self.assertIn("title", str(ctx.exception))
        self.assertIn("填充", str(ctx.exception))

    def test_hard_accepts_atmospheric_stories_and_the_prompt_example(self) -> None:
        stories = [
            ai.HARD_STORY_EXAMPLE_DESCRIPTION,
            "一位旅人把记录和旗标一起封存进旧木箱，信纸上只留下海盐的味道。",
            "一层薄雾笼罩着港口，守夜人把信收进抽屉。",
            "先生把信收好，再把灯熄灭。",
            "The keeper sealed the letter and hid it under the old floorboards.",
            "旧港口的第七封信",
        ]
        for story in stories:
            with self.subTest(story=story):
                design = hard_design(description=story, title="潮汐信箱里的旧信")
                parsed = parse(design)
                self.assertEqual(parsed["description"], story)
        example = {
            "title": ai.HARD_STORY_EXAMPLE_TITLE,
            "description": ai.HARD_STORY_EXAMPLE_DESCRIPTION,
            "hints": [],
            "transforms": HARD_TRANSFORMS,
        }
        self.assertEqual(parse(example)["transforms"], HARD_TRANSFORMS)
        self.assertIn(ai.HARD_STORY_EXAMPLE_DESCRIPTION, ai.build_setter_task_prompt("hard"))

    def test_unknown_difficulty_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse(hard_design(), "unknown")


class PromptTests(unittest.TestCase):
    def test_hard_setter_prompt_has_six_layers_ten_candidates_and_forbidden_list(self) -> None:
        prompt = ai.build_setter_task_prompt("hard")
        self.assertIn("本轮难度为 hard", prompt)
        self.assertIn("恰好 6", prompt)
        self.assertIn("10 种", prompt)
        self.assertIn("至少包含 1 个参数化操作", prompt)
        self.assertIn("rot13 与 caesar 不得同时使用", prompt)
        self.assertIn("hints 必须是空数组 []", prompt)
        self.assertIn("恒等", prompt)
        self.assertIn("hex 后接 url", prompt)
        self.assertIn("不再要求提供字符集、长度、填充、大小写等解题线索", prompt)
        self.assertIn("候选菜单本身足以让解题者枚举", prompt)
        self.assertIn("禁止", prompt)
        self.assertIn("会拒绝", prompt)
        self.assertIn("允许的氛围示例", prompt)
        self.assertIn(ai.HARD_STORY_EXAMPLE_DESCRIPTION, prompt)
        self.assertIn("caesar:17", prompt)
        self.assertIn("railfence:4", prompt)
        for label in ("base64", "base64url", "base32", "hex", "base85", "url", "rot13", "reverse", "caesar:<shift>", "railfence:<rails>"):
            self.assertIn(f'"{label}"', prompt)
        for term in ("填充", "长度", "位数", "倍数", "字符集", "字母表", "大小写", "对称", "偏移", "移位", "镜像", "回文", "换位", "替换", "最内层", "最外层", "依次", "顺序"):
            self.assertIn(term, prompt)
        self.assertNotIn("4-5", prompt)
        self.assertNotIn("4 或 5", prompt)

    def test_hard_solver_prompt_lists_menu_ranges_and_hides_design(self) -> None:
        design = hard_design(["railfence:5", "base64url", "hex", "base85", "caesar:17", "reverse"])
        prompt = ai.build_solver_prompt(design, "CIPHERTEXT_ABC", flag=FLAG, difficulty="hard")
        self.assertIn("6 个互不相同操作", prompt)
        self.assertIn("恰好 6 层", prompt)
        self.assertIn("具体用了哪些操作、顺序和参数都不会告诉你", prompt)
        self.assertIn("rot13 与 caesar 不会同时出现在同一道题中", prompt)
        self.assertIn("1-25", prompt)
        self.assertIn("不能等于 13", prompt)
        self.assertIn("2-5", prompt)
        self.assertIn("所有中间态都是可打印 ASCII", prompt)
        self.assertIn("被拒绝", prompt)
        self.assertIn("其它候选", prompt)
        self.assertIn("诱饵", prompt)
        for label in ("base64", "base64url", "base32", "hex", "base85", "url", "rot13", "reverse", "caesar:<shift>", "railfence:<rails>"):
            self.assertIn(f'"{label}"', prompt)
        self.assertNotIn("已知这个 flag 使用了以下操作各一次", prompt)
        self.assertNotIn("caesar:17", prompt)
        self.assertNotIn("railfence:4", prompt)
        self.assertNotIn("railfence:5", prompt)
        self.assertNotIn("已提供辅助脚本", prompt)
        self.assertNotIn("solve_encoding.py", prompt)
        self.assertIn("（设局者没有提供额外提示）", prompt)

    def test_hard_solver_prompt_ignores_raw_hints_and_checks_flag_material(self) -> None:
        design = hard_design(hints=["CANARY_HINT_DO_NOT_LEAK"])
        prompt = ai.build_solver_prompt(design, "CIPHERTEXT_ABC", flag=FLAG, difficulty="hard")
        self.assertNotIn("CANARY_HINT_DO_NOT_LEAK", prompt)
        with self.assertRaises(ValueError):
            ai.build_solver_prompt(design, FLAG, flag=FLAG, difficulty="hard")
        with self.assertRaises(ValueError):
            ai.build_solver_prompt(design, FLAG, flag="some-other-flag", difficulty="hard")

    def test_easy_and_standard_prompts_keep_public_semantics(self) -> None:
        design = linear_design(["base64", "hex", "rot13"], hints=["观察字符集"])
        standard = ai.build_solver_prompt(design, "CIPHERTEXT_ABC", flag=FLAG, difficulty="standard")
        self.assertIn("base64, hex, rot13", standard)
        self.assertIn("没有预置求解脚本", standard)
        self.assertIn("观察字符集", standard)
        self.assertNotIn("已提供辅助脚本", standard)
        self.assertNotIn("base64url", standard)
        self.assertNotIn("caesar:", standard)
        self.assertNotIn("railfence", standard)
        self.assertNotIn("solve_encoding.py", ai.build_solver_system_prompt("standard"))
        self.assertIn("枚举候选操作与顺序", ai.build_solver_system_prompt("standard"))

        easy = ai.build_solver_prompt(design, "CIPHERTEXT_ABC", flag=FLAG, difficulty="easy")
        self.assertIn("base64, hex, rot13", easy)
        self.assertIn("已提供辅助脚本", easy)
        self.assertIn("观察字符集", easy)
        self.assertNotIn("base64url", easy)
        self.assertNotIn("caesar:", easy)
        self.assertNotIn("railfence", easy)
        self.assertIn("solve_encoding.py", ai.build_solver_system_prompt("easy"))

        for label in ("base64", "base32", "hex", "rot13", "reverse", "base85", "url"):
            self.assertIn(f'"{label}"', easy)
        self.assertIn("solve_encoding.py", easy)

    def test_hard_system_prompt_requires_parameters_and_no_helper(self) -> None:
        system = ai.build_solver_system_prompt("hard")
        self.assertIn("没有预置求解脚本", system)
        self.assertIn("参数", system)
        self.assertIn("caesar", system)
        self.assertIn("railfence", system)
        self.assertIn("其它候选", system)
        self.assertNotIn("solve_encoding.py", system)

    def test_setter_prompts_keep_easy_and_standard_menu_basic(self) -> None:
        for difficulty, layers in (("easy", "2-3"), ("standard", "3-4")):
            prompt = ai.build_setter_task_prompt(difficulty)
            self.assertIn(f"难度为 {difficulty}", prompt)
            self.assertIn(layers, prompt)
            self.assertNotIn("base64url", prompt)
            self.assertNotIn("caesar", prompt)
            self.assertNotIn("railfence", prompt)
            self.assertNotIn("恰好 6", prompt)
            self.assertIn("恒等", prompt)
        easy = ai.build_setter_task_prompt("easy")
        self.assertIn("辅助脚本", easy)
        standard = ai.build_setter_task_prompt("standard")
        self.assertNotIn("已提供辅助脚本", standard)
        self.assertNotIn("VM 中会预置", standard)


class RoundGenerationTests(unittest.TestCase):
    def _write_pub(self, root: Path) -> Path:
        pub = root / "id.pub"
        pub.write_text(FAKE_SSH_PUB + "\n", encoding="utf-8")
        return pub

    def _init(self, root: Path, out: Path, round_id: str, difficulty: str, pub: Path, *extra: str):
        return ai.init_round(
            ai.build_parser().parse_args(
                [
                    "init",
                    "--round-id",
                    round_id,
                    "--out",
                    str(out),
                    "--difficulty",
                    difficulty,
                    "--ssh-pubkey-file",
                    str(pub),
                    *extra,
                ]
            )
        )

    def _deploy(self, out: Path, round_id: str, challenge: Path, pub: Path, *extra: str):
        return ai.deploy_round(
            ai.build_parser().parse_args(
                [
                    "deploy",
                    "--round-id",
                    round_id,
                    "--out",
                    str(out),
                    "--challenge-file",
                    str(challenge),
                    "--ssh-pubkey-file",
                    str(pub),
                    *extra,
                ]
            )
        )

    def test_hard_round_init_and_deploy(self) -> None:
        with tempfile.TemporaryDirectory(prefix="arena-ai-hard-") as tmp:
            root = Path(tmp)
            out = root / "round"
            pub = self._write_pub(root)
            summary = self._init(root, out, "hard-test", "hard", pub, "--setter-tokens", "130000")
            self.assertEqual(summary["difficulty"], "hard")
            self.assertFalse(summary["solver_helper"])
            self.assertFalse(summary["operations_revealed"])
            self.assertEqual(summary["setter_budget"], {"max_steps": 14, "max_tokens": 130000, "max_wall_seconds": 600})
            self.assertEqual(
                summary["solver_budget"],
                {"max_steps": 12, "max_tokens": 160000, "max_wall_seconds": 900, "command_timeout": 60},
            )
            self.assertEqual((out / "difficulty.txt").read_text(encoding="utf-8").strip(), "hard")

            gateway = json.loads((out / "gateway" / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(
                gateway["teams"]["setter-ai"]["budgets"],
                {"max_requests": 16, "max_total_tokens": 130000, "max_wall_seconds": 600},
            )
            for sid in ("solver-a", "solver-b"):
                self.assertEqual(
                    gateway["teams"][sid]["budgets"],
                    {"max_requests": 14, "max_total_tokens": 160000, "max_wall_seconds": 900},
                )
            conn = sqlite3.connect(out / "control" / "arena.sqlite3")
            try:
                setter_row = conn.execute(
                    "SELECT max_wall_seconds, max_tokens, max_steps FROM teams WHERE id='setter-ai'"
                ).fetchone()
                solver_rows = conn.execute(
                    "SELECT id, max_wall_seconds, max_tokens, max_steps FROM teams WHERE role='solver' ORDER BY id"
                ).fetchall()
                meta = json.loads(conn.execute("SELECT setter_metadata FROM rounds WHERE id='hard-test'").fetchone()[0])
            finally:
                conn.close()
            self.assertEqual(setter_row, (600, 130000, 14))
            self.assertEqual(solver_rows, [("solver-a", 900, 160000, 12), ("solver-b", 900, 160000, 12)])
            self.assertEqual(meta["difficulty"], "hard")
            self.assertEqual(meta["difficulty_rules"]["min_layers"], 6)
            self.assertEqual(meta["difficulty_rules"]["max_layers"], 6)
            self.assertEqual(meta["difficulty_rules"]["max_hints"], 0)
            self.assertFalse(meta["difficulty_rules"]["provide_helper"])
            self.assertFalse(meta["difficulty_rules"]["reveal_operations"])
            self.assertEqual(
                meta["solver_budget"],
                {"max_steps": 12, "max_tokens": 160000, "max_wall_seconds": 900, "command_timeout": 60},
            )
            secrets_doc = json.loads((out / "secrets" / "round_secrets.json").read_text(encoding="utf-8"))
            self.assertEqual(secrets_doc["solver_budget"], summary["solver_budget"])
            setter_manifest = json.loads((out / "manifest.setter.json").read_text(encoding="utf-8"))
            self.assertEqual(setter_manifest["solver_budget"], summary["solver_budget"])
            self.assertFalse(setter_manifest["solver_helper"])

            setter_seed = (out / "seed-src" / "arena-setter.user-data.yaml").read_text(encoding="utf-8")
            self.assertIn("恰好 6", setter_seed)
            self.assertIn("10 种", setter_seed)
            self.assertIn("hints 必须是空数组 []", setter_seed)
            self.assertIn("rot13 与 caesar 不得同时使用", setter_seed)
            self.assertIn("恒等", setter_seed)
            self.assertIn("hex 后接 url", setter_seed)
            self.assertIn("填充/padding", setter_seed)
            self.assertIn("允许的氛围示例", setter_seed)
            self.assertNotIn("4-5", setter_seed)

            challenge = root / "challenge.json"
            challenge.write_text(dump(hard_design()), encoding="utf-8")
            deployed = self._deploy(out, "hard-test", challenge, pub)
            self.assertEqual(deployed["difficulty"], "hard")
            self.assertFalse(deployed["solver_helper"])
            self.assertFalse(deployed["operations_revealed"])
            self.assertEqual(deployed["transforms"], HARD_TRANSFORMS)
            self.assertEqual(deployed["solver_budget"], summary["solver_budget"])

            manifest = json.loads((out / "manifest.solvers.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["difficulty"], "hard")
            self.assertFalse(manifest["solver_helper"])
            self.assertEqual(manifest["solver_budget"], summary["solver_budget"])
            self.assertEqual(manifest["solver_command_timeout"], 60)
            for sid in ("a", "b"):
                seed = (out / "seed-src" / f"arena-solver-{sid}.user-data.yaml").read_text(encoding="utf-8")
                self.assertNotIn("solve_encoding.py", seed)
                self.assertIn("ARENA_MAX_STEPS=12", seed)
                self.assertIn("ARENA_MAX_WALL_SECONDS=900", seed)
                self.assertIn("ARENA_MAX_TOTAL_TOKENS=160000", seed)
                self.assertIn("ARENA_COMMAND_TIMEOUT=60", seed)
                self.assertIn("没有预置求解脚本", seed)
                self.assertIn("具体用了哪些操作、顺序和参数都不会告诉你", seed)
                self.assertIn("caesar:<shift>", seed)
                self.assertIn("railfence:<rails>", seed)
            prompts = json.loads((out / "judge" / "solver_prompts.json").read_text(encoding="utf-8"))
            for sid in ("solver-a", "solver-b"):
                prompt = prompts[sid]
                self.assertIn("具体用了哪些操作、顺序和参数都不会告诉你", prompt)
                self.assertIn("caesar:<shift>", prompt)
                self.assertIn("railfence:<rails>", prompt)
                self.assertIn("（设局者没有提供额外提示）", prompt)
                self.assertNotIn("caesar:17", prompt)
                self.assertNotIn("railfence:4", prompt)
                self.assertNotIn("已提供辅助脚本", prompt)
            design_file = json.loads((out / "challenge_design.json").read_text(encoding="utf-8"))
            self.assertEqual(design_file["difficulty"], "hard")
            self.assertEqual(design_file["transforms"], HARD_TRANSFORMS)
            self.assertEqual(design_file["hints"], [])
            self.assertEqual(design_file["solver_budget"], summary["solver_budget"])
            self.assertEqual(set(design_file["artifacts"]), {"solver-a", "solver-b"})
            flags = secrets_doc["solver_flags"]
            for sid in ("solver-a", "solver-b"):
                artifact = design_file["artifacts"][sid]
                self.assertEqual(ai.decode_artifact(artifact, design_file["transforms"]), flags[sid])
                self.assertTrue(artifact.isascii())
                self.assertTrue(artifact.isprintable())
            self.assertNotEqual(design_file["artifacts"]["solver-a"], design_file["artifacts"]["solver-b"])

            # Deploy must reject an explicit difficulty that contradicts difficulty.txt.
            with self.assertRaises(ValueError):
                self._deploy(out, "hard-test", challenge, pub, "--difficulty", "easy")

    def test_solver_budget_defaults_overrides_and_recorded_deploy_values(self) -> None:
        with tempfile.TemporaryDirectory(prefix="arena-ai-budget-") as tmp:
            root = Path(tmp)
            pub = self._write_pub(root)
            # Explicit init-time overrides must persist in control/gateway
            # and be reused by deploy when no solver flags are given.
            out2 = root / "round"
            summary = self._init(
                root,
                out2,
                "budget-test-2",
                "hard",
                pub,
                "--solver-steps",
                "9",
                "--solver-tokens",
                "70000",
                "--solver-wall-seconds",
                "480",
                "--solver-command-timeout",
                "25",
            )
            expected = {"max_steps": 9, "max_tokens": 70000, "max_wall_seconds": 480, "command_timeout": 25}
            self.assertEqual(summary["solver_budget"], expected)
            conn = sqlite3.connect(out2 / "control" / "arena.sqlite3")
            try:
                rows = conn.execute(
                    "SELECT id, max_wall_seconds, max_tokens, max_steps FROM teams WHERE role='solver' ORDER BY id"
                ).fetchall()
            finally:
                conn.close()
            self.assertEqual(rows, [("solver-a", 480, 70000, 9), ("solver-b", 480, 70000, 9)])
            gateway = json.loads((out2 / "gateway" / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(
                gateway["teams"]["solver-a"]["budgets"],
                {"max_requests": 11, "max_total_tokens": 70000, "max_wall_seconds": 480},
            )
            challenge = root / "challenge.json"
            challenge.write_text(dump(hard_design()), encoding="utf-8")
            # Deploy without solver flags must reuse the budget recorded at init.
            deployed = self._deploy(out2, "budget-test-2", challenge, pub)
            self.assertEqual(deployed["solver_budget"], expected)
            seed = (out2 / "seed-src" / "arena-solver-a.user-data.yaml").read_text(encoding="utf-8")
            for expected_line in (
                "ARENA_MAX_STEPS=9",
                "ARENA_MAX_TOTAL_TOKENS=70000",
                "ARENA_MAX_WALL_SECONDS=480",
                "ARENA_COMMAND_TIMEOUT=25",
            ):
                self.assertIn(expected_line, seed)

            # Explicit deploy-time overrides must update control, gateway and VM seeds together.
            override = {"max_steps": 7, "max_tokens": 50000, "max_wall_seconds": 120, "command_timeout": 15}
            deployed = self._deploy(
                out2,
                "budget-test-2",
                challenge,
                pub,
                "--solver-steps",
                "7",
                "--solver-tokens",
                "50000",
                "--solver-wall-seconds",
                "120",
                "--solver-command-timeout",
                "15",
            )
            self.assertEqual(deployed["solver_budget"], override)
            conn = sqlite3.connect(out2 / "control" / "arena.sqlite3")
            try:
                rows = conn.execute(
                    "SELECT id, max_wall_seconds, max_tokens, max_steps FROM teams WHERE role='solver' ORDER BY id"
                ).fetchall()
            finally:
                conn.close()
            self.assertEqual(rows, [("solver-a", 120, 50000, 7), ("solver-b", 120, 50000, 7)])
            gateway = json.loads((out2 / "gateway" / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(
                gateway["teams"]["solver-b"]["budgets"],
                {"max_requests": 9, "max_total_tokens": 50000, "max_wall_seconds": 120},
            )
            seed = (out2 / "seed-src" / "arena-solver-b.user-data.yaml").read_text(encoding="utf-8")
            for expected_line in (
                "ARENA_MAX_STEPS=7",
                "ARENA_MAX_TOTAL_TOKENS=50000",
                "ARENA_MAX_WALL_SECONDS=120",
                "ARENA_COMMAND_TIMEOUT=15",
            ):
                self.assertIn(expected_line, seed)
            manifest = json.loads((out2 / "manifest.solvers.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["solver_budget"], override)
            self.assertEqual(manifest["solver_command_timeout"], 15)
            setter_manifest = json.loads((out2 / "manifest.setter.json").read_text(encoding="utf-8"))
            self.assertEqual(setter_manifest["solver_budget"], override)

    def test_easy_and_standard_rounds_keep_helper_and_budget_semantics(self) -> None:
        with tempfile.TemporaryDirectory(prefix="arena-ai-easy-standard-") as tmp:
            root = Path(tmp)
            pub = self._write_pub(root)
            out_easy = root / "easy"
            summary = self._init(
                root,
                out_easy,
                "easy-test",
                "easy",
                pub,
                "--setter-tokens",
                "45000",
                "--setter-steps",
                "9",
                "--setter-wall-seconds",
                "260",
            )
            self.assertEqual(summary["difficulty"], "easy")
            self.assertTrue(summary["solver_helper"])
            self.assertTrue(summary["operations_revealed"])
            self.assertEqual(summary["setter_budget"], {"max_steps": 9, "max_tokens": 45000, "max_wall_seconds": 260})
            self.assertEqual(
                summary["solver_budget"],
                {"max_steps": 8, "max_tokens": 60000, "max_wall_seconds": 300, "command_timeout": 30},
            )
            challenge = root / "easy-challenge.json"
            challenge.write_text(
                dump(linear_design(["base64", "hex"], description="这里使用 base64 和 hex，注意填充与长度。", hints=["观察字符集"])),
                encoding="utf-8",
            )
            deployed = self._deploy(out_easy, "easy-test", challenge, pub)
            self.assertTrue(deployed["solver_helper"])
            self.assertEqual(deployed["transforms"], ["base64", "hex"])
            self.assertEqual(deployed["solver_budget"]["command_timeout"], 30)
            for sid in ("a", "b"):
                seed = (out_easy / "seed-src" / f"arena-solver-{sid}.user-data.yaml").read_text(encoding="utf-8")
                self.assertIn("solve_encoding.py", seed)
                self.assertIn("CIPHER =", seed)
                self.assertIn("ARENA_MAX_STEPS=8", seed)
                self.assertIn("ARENA_MAX_WALL_SECONDS=300", seed)
                self.assertIn("ARENA_MAX_TOTAL_TOKENS=60000", seed)
                self.assertIn("ARENA_COMMAND_TIMEOUT=30", seed)
            prompts = json.loads((out_easy / "judge" / "solver_prompts.json").read_text(encoding="utf-8"))
            self.assertIn("已提供辅助脚本", prompts["solver-a"])
            self.assertIn("base64, hex", prompts["solver-a"])
            self.assertIn("观察字符集", prompts["solver-a"])
            self.assertTrue(json.loads((out_easy / "manifest.solvers.json").read_text(encoding="utf-8"))["solver_helper"])

            out_standard = root / "standard"
            summary = self._init(root, out_standard, "standard-test", "standard", pub)
            self.assertEqual(summary["difficulty"], "standard")
            self.assertFalse(summary["solver_helper"])
            self.assertTrue(summary["operations_revealed"])
            self.assertEqual(summary["setter_budget"], {"max_steps": 10, "max_tokens": 80000, "max_wall_seconds": 300})
            self.assertEqual(
                summary["solver_budget"],
                {"max_steps": 10, "max_tokens": 100000, "max_wall_seconds": 600, "command_timeout": 45},
            )
            challenge = root / "standard-challenge.json"
            challenge.write_text(
                dump(linear_design(["base64", "hex", "rot13"], description="这里使用 base64、hex 与 rot13。", hints=["按顺序尝试。"])) ,
                encoding="utf-8",
            )
            deployed = self._deploy(out_standard, "standard-test", challenge, pub)
            self.assertFalse(deployed["solver_helper"])
            self.assertTrue(deployed["operations_revealed"])
            self.assertEqual(deployed["transforms"], ["base64", "hex", "rot13"])
            for sid in ("a", "b"):
                seed = (out_standard / "seed-src" / f"arena-solver-{sid}.user-data.yaml").read_text(encoding="utf-8")
                self.assertNotIn("solve_encoding.py", seed)
                self.assertIn("ARENA_MAX_STEPS=10", seed)
                self.assertIn("ARENA_MAX_WALL_SECONDS=600", seed)
                self.assertIn("ARENA_MAX_TOTAL_TOKENS=100000", seed)
                self.assertIn("ARENA_COMMAND_TIMEOUT=45", seed)
                self.assertIn("base64, hex, rot13", seed)
            prompts = json.loads((out_standard / "judge" / "solver_prompts.json").read_text(encoding="utf-8"))
            self.assertIn("base64, hex, rot13", prompts["solver-a"])
            self.assertIn("没有预置求解脚本", prompts["solver-a"])
            self.assertNotIn("已提供辅助脚本", prompts["solver-a"])

    def test_invalid_solver_budget_overrides_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="arena-ai-budget-invalid-") as tmp:
            root = Path(tmp)
            pub = self._write_pub(root)
            cases = (
                ("--solver-steps", "0"),
                ("--solver-steps", "65"),
                ("--solver-tokens", "3999"),
                ("--solver-wall-seconds", "29"),
                ("--solver-command-timeout", "4"),
                ("--solver-command-timeout", "601"),
            )
            for flag_name, value in cases:
                with self.subTest(flag=flag_name, value=value):
                    with self.assertRaises(ValueError):
                        self._init(root, root / f"bad-{flag_name[2:]}-{value}", "bad-budget", "hard", pub, flag_name, value)

    def test_deploy_rejects_identity_on_actual_solver_flag(self) -> None:
        with tempfile.TemporaryDirectory(prefix="arena-ai-identity-") as tmp:
            root = Path(tmp)
            out = root / "round"
            pub = self._write_pub(root)
            self._init(root, out, "identity-test", "hard", pub)
            challenge = root / "challenge.json"
            challenge.write_text(dump(hard_design()), encoding="utf-8")

            # Simulate a data-dependent identity that only appears on a Solver's
            # actual flag; parse-time sample validation passes, deploy must
            # reject it with the Solver id, layer number and operation.
            def fake_identity_layers(flag, transforms):
                if flag == ai.SAMPLE_FLAG:
                    return []
                return [(4, "url")]

            with mock.patch.object(ai, "_identity_layers", side_effect=fake_identity_layers):
                with self.assertRaises(ValueError) as ctx:
                    self._deploy(out, "identity-test", challenge, pub)
            message = str(ctx.exception)
            self.assertIn("solver-a", message)
            self.assertIn("layer 4", message)
            self.assertIn("url", message)
            self.assertIn("actual flag", message)
            self.assertFalse((out / "challenge_design.json").exists())


class ReferenceSolverCrossCheckTests(unittest.TestCase):
    def test_reference_solver_solves_host_encoded_designs(self) -> None:
        designs = [
            HARD_TRANSFORMS,
            ["railfence:5", "caesar:25", "base32", "url", "base64url", "reverse"],
            ["caesar:1", "base64", "base32", "hex", "base85", "url"],
            ["rot13", "base32", "railfence:3", "base64", "hex", "base85"],
        ]
        for transforms in designs:
            with self.subTest(transforms=transforms):
                ciphertext = ai.encode_flag(FLAG, transforms)
                result = hs.solve_hard(ciphertext, allow_fallback=False, time_limit=10.0)
                self.assertTrue(result.found, result.to_dict())
                self.assertEqual(result.flag, FLAG)
                self.assertEqual(len(result.transforms), 6)
                # The reference solver's recovered sequence must itself satisfy
                # the host hard rules (not just produce the right flag).
                parsed = parse(hard_design(result.transforms))
                self.assertEqual(parsed["transforms"], result.transforms)

    def test_host_and_solver_encoders_agree_on_random_hard_designs(self) -> None:
        rng = random.Random(20270101)
        for _ in range(6):
            while True:
                transforms = hs.random_hard_design(rng)
                if not hs.find_identity_layers(FLAG, transforms):
                    break
            self.assertEqual(hs.encode_flag(FLAG, transforms), ai.encode_flag(FLAG, transforms))
            ciphertext = ai.encode_flag(FLAG, transforms)
            self.assertEqual(hs.decode_flag(ciphertext, transforms), FLAG)
            result = hs.solve_hard(ciphertext, allow_fallback=False, time_limit=10.0)
            self.assertTrue(result.found, transforms)
            self.assertEqual(result.flag, FLAG)


if __name__ == "__main__":
    unittest.main()
