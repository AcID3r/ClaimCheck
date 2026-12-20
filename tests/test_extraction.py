"""Extended extraction contract and conservative split controls."""

import json
import unittest

from claimcheck import CASES, check


class ExtractionTests(unittest.TestCase):
    def test_supplied_extraction_cases(self):
        cases = {c["id"]: c for c in json.loads(CASES.read_text(encoding="utf-8"))["cases"]}
        for cid in ("C08", "C12", "C13"):
            with self.subTest(case=cid):
                case = cases[cid]
                result = check(**case["input"], profile="extended")
                self.assertEqual(result["schema_version"], "2.0")
                for claim in result["claims"]:
                    self.assertTrue(claim.pop("reason").strip())
                for field, value in case["expected"].items():
                    if field != "exit_code":
                        self.assertEqual(result[field], value, field)

    def test_repeated_promises_and_unicode_offsets(self):
        answer = "  Hello!\r\n🚀 Launch is free. Returns are free, and\r\n  shipping costs $3 and shipping costs $3."
        result = check("Returns are free. shipping costs $3.", answer, profile="extended")
        self.assertEqual([s["text"] for s in result["claims"]], [
            "🚀 Launch is free.", "Returns are free", "shipping costs $3", "shipping costs $3."
        ])
        self.assertEqual([s["verdict"] for s in result["claims"]],
                         ["not_supported", "supported", "supported", "supported"])
        self.assertEqual(result["ignored"], [{"text": "Hello!", "start": 2, "end": 8}])
        self.assertEqual(result["flags"], [])
        end = 0
        for span in result["ignored"] + result["claims"]:
            self.assertGreaterEqual(span["start"], end)
            end = span["end"]
            self.assertEqual(answer[span["start"]:end], span["text"])

    def test_receipt_scope_stays_attached(self):
        result = check("A receipt is required for returns.",
                       "A receipt is required for returns, and we offer pickup.",
                       profile="extended")
        first, second = result["claims"]
        self.assertEqual(first["text"], "A receipt is required for returns")
        self.assertEqual(first["verdict"], "supported")
        self.assertEqual(second["verdict"], "not_supported")

    def test_keep_unsafe_conjunctions_whole(self):
        for answer in (
            "If unopened, returns and exchanges are allowed.",
            "Returns are free and shipping costs $5 unless opened.",
            "We do not offer pickup and shipping is free.",
            "Gift cards and vouchers cannot be returned.",
            "We accept returns and offer pickup.",
            "Returns are free, and shipping is free, and exchanges.",
            "For members returns are free and shipping is free.",
            "Returns are free and shipping is free for members.",
        ):
            with self.subTest(answer=answer):
                result = check("Returns are free.", answer, profile="extended")
                claim, = result["claims"]
                self.assertEqual(claim["text"], answer)
                self.assertEqual(claim["verdict"], "needs_review")
                self.assertTrue(claim["reason"])
                self.assertEqual(result["flags"], [])

    def test_only_complete_greetings_are_ignored(self):
        result = check("Shipping is free.", "Hi! Thank you. Thanks for asking!", profile="extended")
        self.assertEqual(result["claims"], [])
        self.assertEqual(result["flags"], ["no_claims"])
        self.assertEqual(len(result["ignored"]), 3)
        draft = "Hello, shipping is free. Thanks for asking about our refund policy."
        mixed = check("Shipping is free.", draft, profile="extended")
        self.assertEqual(mixed["ignored"], [])
        self.assertEqual(len(mixed["claims"]), 2)

    def test_core_keeps_original_sentences(self):
        result = check("Returns are free.", "Hi! Returns are free and shipping costs $5.")
        self.assertEqual(len(result["claims"]), 2)
        self.assertEqual([c["verdict"] for c in result["claims"]], ["not_supported"] * 2)
        self.assertNotIn("ignored", result)
