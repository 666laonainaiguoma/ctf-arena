from __future__ import annotations

import json
import random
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

import hard_solver as hs  # noqa: E402
import prepare_ai_round as ai  # noqa: E402


FLAG = "FLAG{" + "0123456789abcdef" * 2 + "}"


class HardSolverPrimitiveTests(unittest.TestCase):
    def test_railfence_classic_vector_and_roundtrip(self) -> None:
        plain = "WEAREDISCOVEREDFLEEATONCE"
        cipher = "WECRLTEERDSOEEFEAOCAIVDEN"
        self.assertEqual(hs.railfence_encode(plain, 3), cipher)
        self.assertEqual(hs.railfence_decode(cipher, 3), plain)
        for rails in hs.RAILFENCE_RAILS:
            for sample in ("A", "AB", "ABC", "hello world", "Flag{0123}"):
                encoded = hs.railfence_encode(sample, rails)
                self.assertEqual(hs.railfence_decode(encoded, rails), sample, (rails, sample))
                self.assertEqual(len(encoded), len(sample))

    def test_caesar_rot13_and_base64url(self) -> None:
        self.assertEqual(hs.caesar_encode("Az-9{FLAG}", 1), "Ba-9{GMBH}")
        self.assertEqual(hs.caesar_decode("Ba-9{GMBH}", 1), "Az-9{FLAG}")
        for shift in hs.CAESAR_SHIFTS:
            encoded = hs.caesar_encode("FLAG{0123456789abcdef}", shift)
            self.assertEqual(hs.caesar_decode(encoded, shift), "FLAG{0123456789abcdef}")
        for bad in (0, 13, 26, -1):
            with self.assertRaises(ValueError):
                hs.caesar_encode("abc", bad)
        # rot13 equals caesar 13 and leaves non-letters untouched.
        self.assertEqual(hs.encode_flag("Az-9", ["rot13"]), "Nm-9")
        raw = b"\xfb\xff\xfe\xff"
        encoded = hs._forward_bytes(raw, "base64url")
        self.assertIn(b"-", encoded)
        self.assertIn(b"_", encoded)
        self.assertEqual(hs._inverse_raw(encoded, "base64url"), raw)

    def test_solver_roundtrip_matches_host_encoder_on_boundary_designs(self) -> None:
        for label, transforms in hs.BOUNDARY_DESIGNS:
            with self.subTest(label=label):
                artifact = hs.encode_flag(FLAG, list(transforms))
                self.assertEqual(artifact, ai.encode_flag(FLAG, list(transforms)))
                self.assertEqual(hs.decode_flag(artifact, list(transforms)), FLAG)
                self.assertEqual(ai.decode_artifact(artifact, list(transforms)), FLAG)
                self.assertTrue(artifact.isascii())
                self.assertTrue(artifact.isprintable())


class HardSolverTests(unittest.TestCase):
    def assertValidHardTransforms(self, transforms) -> None:
        self.assertIsNotNone(transforms)
        self.assertEqual(len(transforms), 6)
        types = [label.split(":", 1)[0] for label in transforms]
        self.assertEqual(len(set(types)), 6, transforms)
        self.assertTrue(any(name in ("caesar", "railfence") for name in types), transforms)
        self.assertFalse("rot13" in types and "caesar" in types, transforms)
        for label in transforms:
            if label.startswith("caesar:"):
                shift = int(label.split(":", 1)[1])
                self.assertTrue(1 <= shift <= 25)
                self.assertNotEqual(shift, 13)
            elif label.startswith("railfence:"):
                rails = int(label.split(":", 1)[1])
                self.assertTrue(2 <= rails <= 5)

    def test_naive_search_space_counts(self) -> None:
        self.assertEqual(hs.count_hard_sequences(), 2943360)
        self.assertEqual(hs.count_legacy_sequences(5), 2520)
        self.assertEqual(hs.count_legacy_sequences(4), 840)
        with self.assertRaises(ValueError):
            hs.count_legacy_sequences(6)

    def test_identity_layer_detection(self) -> None:
        self.assertEqual(hs.find_identity_layers("ABBA", ["reverse"]), [(1, "reverse")])
        self.assertEqual(hs.find_identity_layers(FLAG, ["hex", "url"]), [(2, "url")])
        self.assertEqual(hs.find_identity_layers(FLAG, ["hex", "reverse", "url"]), [(3, "url")])
        self.assertEqual(hs.find_identity_layers(FLAG, ["base64", "hex"]), [])

    def test_boundary_and_random_benchmark(self) -> None:
        summary = hs.run_benchmark(
            count=20,
            seed=20270101,
            include_boundary=True,
            allow_fallback=False,
            time_limit_per_design=15.0,
        )
        self.assertEqual(summary["designs"], 30)
        self.assertEqual(summary["boundary_designs"], 10)
        self.assertEqual(summary["random_designs"], 20)
        self.assertEqual(summary["solved"], 30)
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(summary["collect_all"], True)
        self.assertEqual(summary["non_identity_enforced"], True)
        self.assertGreaterEqual(summary["first_flag_matches"], summary["solved"] - summary["ambiguous"])
        self.assertEqual(summary["naive_hard_sequences"], 2943360)
        self.assertEqual(len(summary["entries"]), 30)
        for entry in summary["entries"]:
            self.assertTrue(entry["found"], entry["label"])
            self.assertTrue(entry["flag_matches"], entry["label"])
            self.assertFalse(entry["timed_out"], entry["label"])
            self.assertFalse(entry["fallback_used"], entry["label"])
            self.assertEqual(entry["flag_matches"], True)
            self.assertGreaterEqual(entry["candidate_count"], 1)
            self.assertEqual(len(entry["candidate_transforms"]), entry["candidate_count"])
            self.assertValidHardTransforms(entry["transforms"])
            self.assertGreater(entry["nodes"], 0)
            self.assertGreater(entry["attempts"], 0)
        # The pruned search explores a tiny fraction of the 2,943,360 valid
        # parameter sequences.  Keep generous upper bounds so the test is not
        # sensitive to host load, while still catching an unpruned search.
        self.assertLess(summary["nodes"]["max"], 100000)
        self.assertLess(summary["elapsed_seconds"]["max"], 15.0)
        self.assertLess(summary["nodes"]["median"], 10000)
        self.assertIsNotNone(summary["worst_elapsed"])
        self.assertIsNotNone(summary["worst_nodes"])
        # Both boundary and random designs must include the "both parameters"
        # case (caesar + railfence) and different layer orders.
        both_param_entries = [
            entry
            for entry in summary["entries"]
            if any(label.startswith("caesar:") for label in entry["transforms"])
            and any(label.startswith("railfence:") for label in entry["transforms"])
        ]
        self.assertGreaterEqual(len(both_param_entries), 5)
        self.assertGreaterEqual(len({entry["label"] for entry in summary["entries"]}), 30)

    def test_specific_awkward_designs_are_solved(self) -> None:
        designs = [
            ["railfence:5", "base64", "hex", "base85", "url", "caesar:25"],
            ["caesar:25", "railfence:5", "base64", "base32", "hex", "base85"],
            ["base64url", "caesar:1", "railfence:2", "base85", "url", "hex"],
            ["rot13", "base32", "railfence:4", "base64", "hex", "base85"],
            ["base85", "base32", "railfence:3", "base64url", "hex", "base64"],
        ]
        for transforms in designs:
            with self.subTest(transforms=transforms):
                self.assertEqual(hs.find_identity_layers(FLAG, transforms), [])
                ciphertext = hs.encode_flag(FLAG, transforms)
                result = hs.solve_hard(ciphertext, allow_fallback=False, time_limit=10.0)
                self.assertTrue(result.found, result.to_dict())
                self.assertEqual(result.flag, FLAG)
                self.assertIn(FLAG, result.flags)
                self.assertValidHardTransforms(result.transforms)
                self.assertLess(result.nodes, hs.count_hard_sequences())
                payload = result.to_dict()
                self.assertTrue(json.loads(json.dumps(payload))["found"])
                # Host rules accept the recovered sequence as a valid hard design.
                parsed = ai.parse_challenge(
                    json.dumps(
                        {
                            "title": ai.HARD_STORY_EXAMPLE_TITLE,
                            "description": ai.HARD_STORY_EXAMPLE_DESCRIPTION,
                            "hints": [],
                            "transforms": result.transforms,
                        },
                        ensure_ascii=False,
                    ),
                    difficulty="hard",
                )
                self.assertEqual(parsed["transforms"], result.transforms)

    def test_legacy_fallback_solves_round5_style_ciphertexts(self) -> None:
        legacy_five = ["base64", "hex", "reverse", "base85", "url"]
        ciphertext = hs.encode_flag(FLAG, legacy_five)
        result = hs.solve_hard(ciphertext)
        self.assertTrue(result.found, result.to_dict())
        self.assertEqual(result.flag, FLAG)
        self.assertTrue(result.fallback_used)
        self.assertTrue(result.primary.exhausted)
        self.assertEqual(result.primary.layers, 6)
        self.assertGreaterEqual(len(result.fallbacks), 1)
        self.assertTrue(all(name in ai.ENCODING_TRANSFORMS for name in result.transforms))
        self.assertEqual(len(result.transforms), 5)
        self.assertIn(FLAG, result.flags)

        # A 4-layer legacy design can be found by the same fallback (an
        # equivalent 5-layer path is acceptable too).
        legacy_four = ["base64", "hex", "reverse", "base32"]
        result4 = hs.solve_hard(hs.encode_flag(FLAG, legacy_four))
        self.assertTrue(result4.found, result4.to_dict())
        self.assertEqual(result4.flag, FLAG)
        self.assertTrue(result4.fallback_used)
        self.assertIn(len(result4.transforms), (4, 5))

        # The hard-only pass alone must not accidentally "solve" this old
        # ciphertext, proving the fallback is what found it.
        hard_only = hs.solve_hard(ciphertext, allow_fallback=False)
        self.assertFalse(hard_only.found)
        self.assertTrue(hard_only.primary.exhausted)

    def test_unsolvable_timeout_and_invalid_input(self) -> None:
        result = hs.solve_hard("not-a-ciphertext")
        self.assertFalse(result.found)
        self.assertFalse(result.timed_out)
        self.assertFalse(result.fallback_used)
        self.assertTrue(result.primary.exhausted)
        self.assertTrue(result.fallbacks)
        self.assertTrue(all(item.exhausted for item in result.fallbacks))
        self.assertLess(result.nodes, 1000)

        timed = hs.solve_hard("A" * 1000, time_limit=1e-9)
        self.assertFalse(timed.found)
        self.assertTrue(timed.timed_out)
        self.assertFalse(timed.primary.completed)

        for bad in ("", "é", "line\nbreak"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    hs.solve_hard(bad)
        with self.assertRaises(ValueError):
            hs.solve_hard("ABC", time_limit=0)
        with self.assertRaises(ValueError):
            hs.encode_flag(FLAG, ["caesar:13"])

    def test_ambiguous_ciphertext_collects_all_candidates(self) -> None:
        # With url immediately followed by caesar, a small fraction of flags
        # produce a ciphertext that also decodes to a second flag-shaped
        # preimage under the swapped order.  The default solver must expose
        # both candidates and mark the ambiguity instead of silently returning
        # only the first one.
        rng = random.Random(12345)
        transforms = ["railfence:2", "base64", "hex", "base85", "url", "caesar:25"]
        for _ in range(10):
            flag = hs._random_flag(rng)
            ciphertext = hs.encode_flag(flag, transforms)
            result = hs.solve_hard(ciphertext, allow_fallback=False)
            if not result.ambiguous:
                continue
            self.assertTrue(result.found)
            self.assertIn(flag, result.flags)
            self.assertGreaterEqual(len(result.flags), 2)
            self.assertEqual(len(result.candidate_transforms), len(result.flags))
            self.assertTrue(result.primary.exhausted)
            self.assertValidHardTransforms(result.transforms)
            for candidate in result.flags:
                self.assertRegex(candidate, r"FLAG\{[0-9a-f]{32}\}")
            for candidate, candidate_transforms in zip(result.flags, result.candidate_transforms):
                self.assertValidHardTransforms(candidate_transforms)
                self.assertEqual(hs.encode_flag(candidate, candidate_transforms), ciphertext)
            # First-only mode is faster but returns only one (possibly
            # non-host-issued) candidate and does not claim ambiguity.
            first_only = hs.solve_hard(ciphertext, allow_fallback=False, collect_all=False)
            self.assertTrue(first_only.found)
            self.assertFalse(first_only.ambiguous)
            self.assertEqual(len(first_only.flags), 1)
            self.assertEqual(first_only.flag, result.flag)
            return
        self.fail("deterministic ambiguous sample was not found")

    def test_cli_single_ciphertext_and_benchmark_json(self) -> None:
        transforms = ["base64url", "railfence:5", "caesar:25", "hex", "base85", "reverse"]
        ciphertext = hs.encode_flag(FLAG, transforms)
        with tempfile.TemporaryDirectory(prefix="arena-hard-solver-cli-") as tmp:
            cipher_file = Path(tmp) / "cipher.txt"
            cipher_file.write_text(ciphertext + "\n", encoding="utf-8")
            completed = subprocess.run(
                [
                    sys.executable,
                    str(INFRA / "hard_solver.py"),
                    "--ciphertext-file",
                    str(cipher_file),
                    "--json",
                    "--no-fallback",
                    "--time-limit",
                    "20",
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertTrue(payload["found"])
        self.assertEqual(payload["flag"], FLAG)
        self.assertFalse(payload["fallback_used"])
        self.assertEqual(payload["primary"]["layers"], 6)
        self.assertValidHardTransforms(payload["transforms"])

        benchmark = subprocess.run(
            [
                sys.executable,
                str(INFRA / "hard_solver.py"),
                "--benchmark",
                "2",
                "--no-boundary",
                "--no-fallback",
                "--json",
                "--time-limit-per-design",
                "20",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(benchmark.returncode, 0, benchmark.stderr)
        summary = json.loads(benchmark.stdout)
        self.assertEqual(summary["designs"], 2)
        self.assertEqual(summary["solved"], 2)
        self.assertEqual(summary["failed"], 0)

    def test_cli_rejects_bad_arguments(self) -> None:
        missing = subprocess.run(
            [sys.executable, str(INFRA / "hard_solver.py")],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(missing.returncode, 2)
        self.assertIn("--ciphertext", missing.stderr)
        both = subprocess.run(
            [
                sys.executable,
                str(INFRA / "hard_solver.py"),
                "--benchmark",
                "1",
                "--ciphertext",
                "ABC",
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(both.returncode, 2)
        self.assertIn("cannot be combined", both.stderr)


if __name__ == "__main__":
    unittest.main()
