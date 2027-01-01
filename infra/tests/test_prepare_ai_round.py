from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INFRA = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(INFRA)):
    if path not in sys.path:
        sys.path.insert(0, path)

import prepare_ai_round as ai  # noqa: E402


FAKE_SSH_PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDummyTestPublicKeyOnly test@example"
FLAG = "FLAG{" + "0123456789abcdef" * 2 + "}"


def make_design(transforms, *, description=None, hints=None, title="测试谜题"):
    return {
        "title": title,
        "description": description
        if description is not None
        else "一份被多层包装的记录，请根据字符集、长度和填充特征还原其中的 flag。",
        "hints": hints if hints is not None else ["注意末尾填充与字符集变化。"],
        "transforms": transforms,
    }


def dump(design) -> str:
    return json.dumps(design, ensure_ascii=False)


class TransformTests(unittest.TestCase):
    def test_all_transforms_and_new_operations_roundtrip(self) -> None:
        for op in ai.ENCODING_TRANSFORMS:
            artifact = ai.encode_flag(FLAG, [op])
            self.assertEqual(ai.decode_artifact(artifact, [op]), FLAG, op)
            self.assertTrue(artifact.isascii(), op)
        for order in (
            ["base64", "base32", "hex", "rot13", "reverse"],
            ["base85", "url", "rot13", "reverse"],
            ["url", "base64", "reverse", "base85", "hex"],
        ):
            artifact = ai.encode_flag(FLAG, order)
            self.assertEqual(ai.decode_artifact(artifact, order), FLAG, order)
            self.assertTrue(artifact.isascii(), order)

    def test_helper_script_supports_new_operations(self) -> None:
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
    def test_parsing_enforces_layer_counts_per_difficulty(self) -> None:
        self.assertEqual(ai.parse_challenge(dump(make_design(["base64", "hex"])), difficulty="easy")["difficulty"], "easy")
        self.assertEqual(ai.parse_challenge(dump(make_design(["base64", "hex", "rot13"])), difficulty="easy")["transforms"], ["base64", "hex", "rot13"])
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(["base64", "hex", "rot13", "reverse"])), difficulty="easy")

        self.assertEqual(len(ai.parse_challenge(dump(make_design(["base64", "hex", "rot13"])), difficulty="standard")["transforms"]), 3)
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(["base64", "hex"])), difficulty="standard")
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(["base64", "hex", "rot13", "reverse", "base85"])), difficulty="standard")

        hard = make_design(["base85", "url", "rot13", "reverse"])
        self.assertEqual(ai.parse_challenge(dump(hard), difficulty="hard")["transforms"], ["base85", "url", "rot13", "reverse"])
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(["base64", "hex", "rot13"])), difficulty="hard")
        hard5 = make_design(["base64", "base32", "hex", "rot13", "reverse"], description="一段很长的多层包装记录，末尾有等号，请观察长度与填充。")
        self.assertEqual(len(ai.parse_challenge(dump(hard5), difficulty="hard")["transforms"]), 5)
        self.assertEqual(ai.parse_challenge(dump(hard), difficulty="hard")["difficulty"], "hard")

    def test_hard_mode_rejects_operation_name_leaks_and_extra_hints(self) -> None:
        base = ["base85", "url", "rot13", "hex"]
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(base, description="这里用了十六进制包装。")), difficulty="hard")
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(base, description="先做 base85，再做其他步骤。")), difficulty="hard")
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(base, hints=["观察字符集", "试试 ROT13"])), difficulty="hard")
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(base, title="十六进制谜题")), difficulty="hard")
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(base, hints=["a", "b", "c"])), difficulty="hard")
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(base, hints=["x" * 241])), difficulty="hard")
        # Naming an operation that is NOT used is allowed (it can be a decoy),
        # and the same leak check does not apply to easy/standard.
        decoy = make_design(["base85", "url", "rot13", "reverse"], description="不要被 base64 的外观骗了，关键是长度和填充。")
        self.assertEqual(ai.parse_challenge(dump(decoy), difficulty="hard")["transforms"], ["base85", "url", "rot13", "reverse"])
        easy = make_design(["base64", "hex"], description="这里使用 base64 和 hex。")
        self.assertEqual(ai.parse_challenge(dump(easy), difficulty="easy")["transforms"], ["base64", "hex"])

    def test_duplicate_and_unknown_operations_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(["base64", "hex", "hex", "reverse"])), difficulty="hard")
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(["base64", "rot47", "rot13", "reverse"])), difficulty="hard")
        with self.assertRaises(ValueError):
            ai.parse_challenge(dump(make_design(["base64", "hex", "rot13"])), difficulty="unknown")


class PromptTests(unittest.TestCase):
    def test_hard_prompt_hides_operation_set_and_has_no_helper(self) -> None:
        transforms = ["base85", "url", "rot13", "reverse"]
        design = make_design(transforms)
        prompt = ai.build_solver_prompt(design, "CIPHERTEXT_ABC", flag=FLAG, difficulty="hard")
        self.assertIn("具体用了哪些操作不会告诉你", prompt)
        self.assertIn("4–5", prompt)
        self.assertIn("候选操作定义", prompt)
        for op in ai.ENCODING_TRANSFORMS:
            self.assertIn(op, prompt)  # full menu is visible, used subset is not disclosed
        self.assertNotIn("已知这个 flag 使用了以下操作各一次", prompt)
        self.assertNotIn("base85, reverse, rot13, url", prompt)
        self.assertNotIn("solve_encoding.py", prompt)
        self.assertNotIn("已提供辅助脚本", prompt)
        self.assertNotIn("solve_encoding.py", ai.build_solver_system_prompt("hard"))
        self.assertIn("枚举候选操作与顺序", ai.build_solver_system_prompt("hard"))

    def test_standard_and_easy_prompts_reveal_operations_without_or_with_helper(self) -> None:
        design = make_design(["base64", "hex", "rot13"])
        standard = ai.build_solver_prompt(design, "CIPHERTEXT_ABC", flag=FLAG, difficulty="standard")
        self.assertIn("base64, hex, rot13", standard)
        self.assertIn("没有预置求解脚本", standard)
        self.assertNotIn("已提供辅助脚本", standard)
        self.assertNotIn("solve_encoding.py", ai.build_solver_system_prompt("standard"))

        easy = ai.build_solver_prompt(design, "CIPHERTEXT_ABC", flag=FLAG, difficulty="easy")
        self.assertIn("base64, hex, rot13", easy)
        self.assertIn("已提供辅助脚本", easy)
        self.assertIn("solve_encoding.py", ai.build_solver_system_prompt("easy"))
        self.assertIn("难度为 hard", ai.build_setter_task_prompt("hard"))
        self.assertIn("4-5", ai.build_setter_task_prompt("hard"))
        self.assertIn("2-3", ai.build_setter_task_prompt("easy"))
        self.assertIn("3-4", ai.build_setter_task_prompt("standard"))

    def test_flag_material_is_never_embedded_in_solver_prompt(self) -> None:
        design = make_design(["base64", "hex", "rot13"])
        with self.assertRaises(ValueError):
            ai.build_solver_prompt(design, FLAG, flag=FLAG, difficulty="easy")
        with self.assertRaises(ValueError):
            ai.build_solver_prompt(design, FLAG, flag="some-other-flag", difficulty="easy")


class RoundGenerationTests(unittest.TestCase):
    def test_hard_round_init_and_deploy(self) -> None:
        with tempfile.TemporaryDirectory(prefix="arena-ai-hard-") as tmp:
            root = Path(tmp)
            out = root / "round"
            pub = root / "id.pub"
            pub.write_text(FAKE_SSH_PUB + "\n", encoding="utf-8")
            init_args = ai.build_parser().parse_args(
                [
                    "init",
                    "--round-id",
                    "hard-test",
                    "--out",
                    str(out),
                    "--difficulty",
                    "hard",
                    "--setter-tokens",
                    "130000",
                    "--ssh-pubkey-file",
                    str(pub),
                ]
            )
            summary = ai.init_round(init_args)
            self.assertEqual(summary["difficulty"], "hard")
            self.assertFalse(summary["solver_helper"])
            self.assertFalse(summary["operations_revealed"])
            self.assertEqual(summary["setter_budget"]["max_steps"], 12)
            self.assertEqual(summary["setter_budget"]["max_tokens"], 130000)
            self.assertEqual(summary["setter_budget"]["max_wall_seconds"], 420)
            self.assertEqual((out / "difficulty.txt").read_text(encoding="utf-8").strip(), "hard")

            gateway = json.loads((out / "gateway" / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(gateway["teams"]["setter-ai"]["budgets"], {"max_requests": 14, "max_total_tokens": 130000, "max_wall_seconds": 420})
            conn = sqlite3.connect(out / "control" / "arena.sqlite3")
            try:
                row = conn.execute("SELECT max_wall_seconds, max_tokens, max_steps FROM teams WHERE id='setter-ai'").fetchone()
                meta = json.loads(conn.execute("SELECT setter_metadata FROM rounds WHERE id='hard-test'").fetchone()[0])
            finally:
                conn.close()
            self.assertEqual(row, (420, 130000, 12))
            self.assertEqual(meta["difficulty"], "hard")
            self.assertEqual(meta["setter_budget"], {"max_wall_seconds": 420, "max_tokens": 130000, "max_steps": 12})
            self.assertFalse(meta["difficulty_rules"]["provide_helper"])
            self.assertFalse(meta["difficulty_rules"]["reveal_operations"])

            setter_seed = (out / "seed-src" / "arena-setter.user-data.yaml").read_text(encoding="utf-8")
            self.assertIn("难度为 hard", setter_seed)
            self.assertIn("4-5", setter_seed)
            self.assertIn("不得在 title、description 或 hints 中出现你实际使用的操作名称", setter_seed)

            challenge = root / "challenge.json"
            design = make_design(["base85", "url", "rot13", "reverse"])
            challenge.write_text(dump(design), encoding="utf-8")
            deploy_args = ai.build_parser().parse_args(
                [
                    "deploy",
                    "--round-id",
                    "hard-test",
                    "--out",
                    str(out),
                    "--challenge-file",
                    str(challenge),
                    "--ssh-pubkey-file",
                    str(pub),
                ]
            )
            deployed = ai.deploy_round(deploy_args)
            self.assertEqual(deployed["difficulty"], "hard")
            self.assertFalse(deployed["solver_helper"])
            self.assertFalse(deployed["operations_revealed"])
            self.assertEqual(deployed["transforms"], ["base85", "url", "rot13", "reverse"])

            manifest = json.loads((out / "manifest.solvers.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["difficulty"], "hard")
            self.assertFalse(manifest["solver_helper"])
            for sid in ("a", "b"):
                seed = (out / "seed-src" / f"arena-solver-{sid}.user-data.yaml").read_text(encoding="utf-8")
                self.assertNotIn("solve_encoding.py", seed)
                self.assertIn("没有预置求解脚本", seed)
                self.assertIn("具体用了哪些操作不会告诉你", seed)
            prompts = json.loads((out / "judge" / "solver_prompts.json").read_text(encoding="utf-8"))
            self.assertIn("具体用了哪些操作不会告诉你", prompts["solver-a"])
            design_file = json.loads((out / "challenge_design.json").read_text(encoding="utf-8"))
            self.assertEqual(design_file["difficulty"], "hard")
            self.assertEqual(design_file["transforms"], ["base85", "url", "rot13", "reverse"])
            # Deploy must reject an explicit difficulty that contradicts difficulty.txt.
            mismatch_args = ai.build_parser().parse_args(
                [
                    "deploy",
                    "--round-id",
                    "hard-test",
                    "--out",
                    str(out),
                    "--challenge-file",
                    str(challenge),
                    "--difficulty",
                    "easy",
                    "--ssh-pubkey-file",
                    str(pub),
                ]
            )
            with self.assertRaises(ValueError):
                ai.deploy_round(mismatch_args)

    def test_easy_round_provides_helper_and_standard_round_does_not(self) -> None:
        with tempfile.TemporaryDirectory(prefix="arena-ai-easy-") as tmp:
            root = Path(tmp)
            pub = root / "id.pub"
            pub.write_text(FAKE_SSH_PUB + "\n", encoding="utf-8")
            out = root / "round"
            init_args = ai.build_parser().parse_args(
                [
                    "init",
                    "--round-id",
                    "easy-test",
                    "--out",
                    str(out),
                    "--difficulty",
                    "easy",
                    "--setter-tokens",
                    "45000",
                    "--setter-steps",
                    "9",
                    "--setter-wall-seconds",
                    "260",
                    "--ssh-pubkey-file",
                    str(pub),
                ]
            )
            summary = ai.init_round(init_args)
            self.assertEqual(summary["difficulty"], "easy")
            self.assertTrue(summary["solver_helper"])
            self.assertTrue(summary["operations_revealed"])
            self.assertEqual(summary["setter_budget"], {"max_steps": 9, "max_tokens": 45000, "max_wall_seconds": 260})
            challenge = root / "challenge.json"
            challenge.write_text(dump(make_design(["base64", "hex"])), encoding="utf-8")
            deploy_args = ai.build_parser().parse_args(
                [
                    "deploy",
                    "--round-id",
                    "easy-test",
                    "--out",
                    str(out),
                    "--challenge-file",
                    str(challenge),
                    "--ssh-pubkey-file",
                    str(pub),
                ]
            )
            deployed = ai.deploy_round(deploy_args)
            self.assertTrue(deployed["solver_helper"])
            self.assertEqual(deployed["transforms"], ["base64", "hex"])
            for sid in ("a", "b"):
                seed = (out / "seed-src" / f"arena-solver-{sid}.user-data.yaml").read_text(encoding="utf-8")
                self.assertIn("solve_encoding.py", seed)
                self.assertIn("CIPHER =", seed)
            prompts = json.loads((out / "judge" / "solver_prompts.json").read_text(encoding="utf-8"))
            self.assertIn("已提供辅助脚本", prompts["solver-a"])
            self.assertIn("base64, hex", prompts["solver-a"])
            self.assertTrue(json.loads((out / "manifest.solvers.json").read_text(encoding="utf-8"))["solver_helper"])


if __name__ == "__main__":
    unittest.main()
