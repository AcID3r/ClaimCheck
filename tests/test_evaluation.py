import copy
import json
import unittest

import evaluate
from review_audit import audit


class EvaluationTests(unittest.TestCase):
    def test_all_fixture_projections(self):
        cases = json.loads(evaluate.claimcheck.CASES.read_text(encoding="utf-8"))["cases"]
        self.assertEqual(len(cases), 23)
        for case in cases:
            with self.subTest(case=case["id"]):
                profile = "core" if case["stage"] == "P0" else "extended"
                self.assertTrue(evaluate.passes(case, evaluate.run(case["input"], profile)))

    def test_duplicate_and_bad_evidence_cost_precision(self):
        case = json.loads(evaluate.claimcheck.CASES.read_text(encoding="utf-8"))["cases"][0]
        result = evaluate.run(case["input"], "core")
        result["claims"] *= 2
        self.assertEqual(evaluate.counts(case, result)[0], (1, 2))
        result["claims"][0]["evidence"] = []
        self.assertEqual(evaluate.counts(case, result)[0], (0, 2))
        self.assertFalse(evaluate.passes(case, result))
        self.assertIn("unverified", evaluate.metric([(0, 0)]))

    def test_review_manifest(self):
        row = dict(draft_id="demo", family="mock-family", split="holdout", policy_revision="mock",
                   approval_ref="synthetic", reviews=[dict(reviewer="a", label_digest="abc"),
                                                      dict(reviewer="b", label_digest="abc")],
                   verdicts=["supported", "contradicted", "not_supported"])
        self.assertFalse(audit([row])["holdout_size_met"])
        self.assertTrue(audit([dict(row, draft_id=str(i)) for i in range(200)])["holdout_size_met"])
        with self.assertRaises(ValueError):
            audit([row, dict(row, draft_id="variant", split="pilot")])
        with self.assertRaises(ValueError):
            audit([dict(row, draft_id="C03")])
        other = copy.deepcopy(row)
        other["reviews"][1]["label_digest"] = "xyz"
        with self.assertRaises(ValueError):
            audit([other])
        self.assertEqual(audit([dict(other, resolution_ref="mock")])["holdout_disagreements"], 1)
        with self.assertRaises(ValueError):
            audit([dict(row, reviews=[row["reviews"][0]] * 2)])
