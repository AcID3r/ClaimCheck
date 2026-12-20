import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import claimcheck
from claimcheck import check, InputError

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "documents" / "ClaimCheck_Cases_v1.0.json").read_text(encoding="utf-8"))
CORE = {case["id"]: case for case in DATA["cases"] if case["stage"] == "P0"}


class CoreTests(unittest.TestCase):
    def assert_fields(self, got, wanted, path):
        if isinstance(wanted, dict):
            for key, value in wanted.items():
                self.assertIn(key, got, path)
                self.assert_fields(got[key], value, f"{path}.{key}")
        elif isinstance(wanted, list):
            self.assertEqual(len(got), len(wanted), path)
            for i, value in enumerate(wanted):
                self.assert_fields(got[i], value, f"{path}[{i}]")
        else:
            self.assertEqual(got, wanted, path)

    def test_core_cases(self):
        self.assertEqual(sorted(CORE), "C01 C02 C03 C04 C05 C06 C21 C22 C23".split())
        for cid, case in CORE.items():
            with self.subTest(case=cid):
                inputs, expected = case["input"], case["expected"]
                if "error" in expected:
                    with self.assertRaises(InputError) as caught:
                        check(**inputs)
                    self.assertEqual(str(caught.exception), expected["error"])
                    continue
                result = check(**inputs)
                self.assertEqual(result["schema_version"], "1.0")
                self.assert_fields(result["claims"], expected["claims"], cid + ".claims")
                self.assertEqual(result, check(**inputs))
                for claim in result["claims"]:
                    self.assertTrue(claim["reason"].strip())
                    self.assertEqual(inputs["answer"][claim["start"]:claim["end"]], claim["text"])
                    for quote in claim["evidence"]:
                        self.assertEqual(inputs["reference"][quote["start"]:quote["end"]], quote["text"])

    def test_unseen_amounts_and_partial_phrases(self):
        claims = check("Exchanges cost $8.", "Exchanges cost $8. Exchanges cost $18. $8.")["claims"]
        self.assertEqual([c["verdict"] for c in claims],
                         ["supported", "not_supported", "not_supported"])

    def test_spans_and_first_evidence(self):
        result = check("Café ☕. Café ☕.", "  Café  ☕.\r\nCafé ☕.")
        a, b = result["claims"]
        self.assertEqual([(c["start"], c["end"]) for c in (a, b)], [(2, 10), (12, 19)])
        for c in (a, b):
            self.assertEqual(c["evidence"], [{"text": "Café ☕.", "start": 0, "end": 7}])

    def test_decimal_abbreviation_and_final_period(self):
        policy = "Dr. Li pays $2.50. Returns are free."
        claims = check(policy, "Dr. Li pays $2.50. Returns are free")["claims"]
        self.assertEqual([c["verdict"] for c in claims], ["supported", "supported"])
        for answer in ("Returns are free...", "returns are free.", "Returns are free if sealed.",
                       "Returns are free, and pickup is free."):
            self.assertEqual(check(policy, answer)["claims"][0]["verdict"], "not_supported")

    def test_validation_order(self):
        for reference in (None, "", "\t"):
            with self.assertRaisesRegex(InputError, "^invalid_reference$"):
                check(reference, " ")
        with self.assertRaisesRegex(InputError, "^invalid_answer$"):
            check("Valid.", 0)


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.policy = Path(tmp.name) / "policy.txt"
        self.answer = Path(tmp.name) / "answer.txt"

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "claimcheck", *args], cwd=ROOT,
                              capture_output=True, text=True, timeout=10)

    def files(self, policy, answer):
        self.policy.write_bytes(policy.encode())
        self.answer.write_bytes(answer.encode())
        return self.run_cli("check", self.policy, self.answer)

    def test_demo(self):
        proc = self.run_cli("demo")
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        self.assertEqual([s for s in proc.stdout.splitlines() if s.startswith("C")],
                         ["C01", "C02", "C03"])
        self.assertEqual(proc.stdout.count("[not_supported]"), 2)
        self.assertEqual(proc.stdout.count("Policy [0,43)"), 2)

    def test_file_results(self):
        for policy, answer in [("First.\r\n🚀 OK.", "No.\r\n🚀 OK."), ("Free.", "Paid.")]:
            proc = self.files(policy, answer)
            self.assertEqual((proc.returncode, proc.stderr), (0, ""))
            self.assertEqual(json.loads(proc.stdout), check(policy, answer))

    def test_blank_files(self):
        for cid in ("C05", "C06"):
            case = CORE[cid]
            expected = case["expected"]
            proc = self.files(*[case["input"][k] for k in ("reference", "answer")])
            self.assertEqual((proc.returncode, proc.stdout, proc.stderr.strip()),
                             (expected["exit_code"], "", expected["error"]), cid)

    def test_bad_arguments_files_and_encoding(self):
        self.answer.write_bytes(b"\xff")
        self.policy.write_bytes(b"Policy.")
        for args, error in [(("check", "private"), "invalid_arguments"),
                            (("check", self.policy, self.answer), "unreadable_answer"),
                            (("check", self.policy.with_suffix(".missing"), self.answer),
                             "unreadable_reference")]:
            proc = self.run_cli(*args)
            self.assertEqual((proc.returncode, proc.stdout, proc.stderr.strip()), (2, "", error))

    def test_internal_failure_is_private(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(claimcheck, "check", side_effect=RuntimeError("private")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(claimcheck.main(["demo"]), 1)
        self.assertEqual((out.getvalue(), err.getvalue()), ("", "processing_failed\n"))
