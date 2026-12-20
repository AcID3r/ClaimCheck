"""B1 compatibility, configuration and policy isolation tests."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import claimcheck
from claimcheck import InputError, check

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads(claimcheck.CASES.read_text(encoding="utf-8"))
CASES = {case["id"]: case["input"] for case in DATA["cases"]}
POLICY = CASES["C19"]["reference"]
WORDING = CASES["C19"]["answer"]


class ProfileTests(unittest.TestCase):
    def test_default_is_unchanged_after_extended_run(self):
        core = check(**CASES["C04"])
        check(POLICY, WORDING, profile="extended")
        self.assertEqual(core, check(**CASES["C04"], profile="core", verifier="literal"))
        self.assertEqual(set(core), {"claims", "schema_version"})
        self.assertEqual(core["schema_version"], "1.0")
        self.assertEqual(core["claims"][0]["verdict"], "not_supported")

    def test_extended_preview_and_exact_citation(self):
        result = check(POLICY, WORDING, profile="extended")
        self.assertEqual(result["schema_version"], "2.0")
        for field in ("ignored", "missing_fact_ids", "flags"):
            self.assertEqual(result[field], [])
        claim, = result["claims"]
        self.assertEqual(claim["verdict"], "supported")
        self.assertEqual(claim["evidence"], [{"text": POLICY[44:78], "start": 44, "end": 78}])
        self.assertTrue(claim["reason"].strip())

    def test_no_equivalence_leakage(self):
        for policy, answer, profile in [
            (POLICY, WORDING, "core"),
            (CASES["C21"]["reference"], WORDING, "extended"),
            (POLICY + " A receipt is optional for returns.", WORDING, "extended"),
            (POLICY, "You do not need a receipt for returns.", "extended"),
            (POLICY, "You need a receipt for returns if opened.", "extended"),
        ]:
            with self.subTest(policy=policy, answer=answer, profile=profile):
                claim, = check(policy, answer, profile=profile)["claims"]
                self.assertNotEqual(claim["verdict"], "supported")
        self.assertEqual(claimcheck._resolve_rules("fr", POLICY, {}), {})

    def test_configuration_fails_before_scanning(self):
        for options, error in [
            ({"profile": "other"}, "invalid_profile"),
            ({"profile": []}, "invalid_profile"),
            ({"language": "fr"}, "unsupported_language"),
            ({"verifier": "remote"}, "unavailable_verifier"),
            ({"verifier": "extended"}, "incompatible_verifier"),
            ({"profile": "extended", "verifier": "literal"}, "incompatible_verifier"),
            ({"mode": "extended"}, "unknown_option"),
            ({"required_facts": []}, "extended_only"),
            ({"profile": "extended", "required_facts": {}}, "invalid_checklist"),
        ]:
            with self.subTest(options=options), self.assertRaisesRegex(InputError, "^" + error + "$"):
                check("", "", **options)

    def test_missing_component_cannot_downgrade(self):
        with patch.dict(claimcheck._VERIFIERS, {"extended": None}):
            with self.assertRaisesRegex(InputError, "unavailable_verifier"):
                check(POLICY, WORDING, profile="extended")
            self.assertEqual(check(POLICY, WORDING)["schema_version"], "1.0")

    def test_bad_rule_cannot_create_evidence(self):
        with patch.dict(claimcheck._RULES, {("en", POLICY): ((WORDING, "Missing."),)}):
            with self.assertRaisesRegex(InputError, "invalid_equivalence"):
                check(POLICY, WORDING, profile="extended")
            self.assertEqual(check(POLICY, WORDING)["claims"][0]["verdict"], "not_supported")

    def test_command_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = Path(tmp) / "policy.txt"
            draft = Path(tmp) / "draft.txt"
            policy.write_text(POLICY, encoding="utf-8")
            draft.write_text(WORDING, encoding="utf-8")

            def run(*args):
                return subprocess.run([sys.executable, "-m", "claimcheck", "check",
                                       policy, draft, *args], cwd=ROOT, capture_output=True,
                                      text=True, timeout=10)

            for profile in ("core", "extended"):
                proc = run("--profile", profile)
                self.assertEqual((proc.returncode, proc.stderr), (0, ""))
                self.assertEqual(json.loads(proc.stdout), check(POLICY, WORDING, profile=profile))
            for option, value, error in [
                ("--prof", "extended", "invalid_arguments"),
                ("--profile", "unknown", "invalid_profile"),
                ("--verifier", "private", "unavailable_verifier"),
                ("--language", "fr", "unsupported_language"),
            ]:
                proc = run(option, value)
                self.assertEqual((proc.returncode, proc.stdout, proc.stderr.strip()), (2, "", error))
