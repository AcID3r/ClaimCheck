import unittest
from review_demo import Trial, InputError


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.trial = Trial()

    def put(self, policy, selected=None, profile="extended"):
        return self.trial.dispatch("/v1/trial/policy", dict(reference=policy,
                                   required_ids=selected or [], profile=profile))

    def check(self, context, draft, checklist=None):
        return self.trial.dispatch("/v1/checks", dict(policy_id="custom", draft_revision="d1",
            policy_revision=context["policy_revision"], answer=draft, checklist_id=checklist))

    def test_custom_and_replacement(self):
        first = self.put("Delivery costs $8. A signature is required.", ["statement-2"])
        draft = "Delivery costs $10. We deliver on Sundays."
        result = self.check(first, draft, "required")["result"]
        self.assertEqual([c["verdict"] for c in result["claims"]], ["contradicted", "not_supported"])
        self.assertEqual(result["missing_fact_ids"], ["statement-2"])
        self.assertEqual(self.check(first, first["reference"], "required")["result"]["missing_fact_ids"], [])
        second = self.put("Delivery costs $10.")
        self.assertEqual(self.check(second, draft)["result"]["claims"][0]["verdict"], "supported")
        with self.assertRaisesRegex(InputError, "stale_revision"):
            self.check(first, draft)
        self.assertEqual(self.trial.dispatch("/v1/review/context", {"policy_id":"returns"})["activation_sequence"], 1)

    def test_isolated_sessions(self):
        self.put("Other private test policy.")
        with self.assertRaisesRegex(InputError, "unknown_revision"):
            Trial().dispatch("/v1/review/context", {"policy_id": "custom"})

    def test_custom_core_and_offsets(self):
        policy = "Café 🚀.\r\nAccess is free. Access is free."
        items = self.trial.dispatch("/v1/trial/preview", {"reference":policy})["statements"]
        self.assertEqual(len(items), 2)
        self.assertEqual(policy[items[1]["start"]:items[1]["end"]], "Access is free.")
        ctx = self.put(policy, profile="core")
        self.assertEqual(self.check(ctx, "Access is free.")["result"]["schema_version"], "1.0")
        with self.assertRaisesRegex(InputError, "extended_only"):
            self.put(policy, ["statement-1"], "core")

    def test_invalid_inputs(self):
        for text in (" ", "a"*100001, "a\x00b"):
            with self.assertRaises(InputError):
                self.put(text)
        for selection in [["statement-9"], ["statement-1"]*2]:
            with self.assertRaises(InputError):
                self.put("A test.", selection)
