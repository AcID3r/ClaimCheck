import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from claimcheck import CASES, InputError, check

DATA = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
INPUTS = {c["id"]: c["input"] for c in DATA}
POLICY = INPUTS["C09"]["reference"]
RECEIPT = INPUTS["C09"]["required_facts"][0]


def pilot(reference, answer, facts=None):
    return check(reference, answer, profile="extended", required_facts=facts)


class ConflictTests(unittest.TestCase):
    def test_fee_exception_does_not_disappear(self):
        fee = "Delivery costs $5."
        free = "Delivery is free."
        self.assertEqual(pilot(fee, free)["claims"][0]["verdict"], "contradicted")
        policy = fee + " Delivery is free for members."
        claim, = pilot(policy, fee)["claims"]
        self.assertEqual(claim["verdict"], "needs_review")
        self.assertEqual(len(claim["evidence"]), 2)

    def test_numeric_pairs(self):
        for policy, changed, incomplete in [
            ("Refunds take 5 business days.", "Refunds take 7 business days.", "Refunds take 5 days."),
            ("Delivery costs $4.50.", "Delivery costs $4.05.", "Delivery costs $4.50 per order."),
            ("Refunds cost $3 if opened.", "Refunds cost $0 if opened.", "Refunds cost $3 if sealed."),
            ("The delivery fee is $5.", "The delivery fee is $50.", "The delivery fee is £5."),
            ("The refund window is 2 weeks from purchase.", "The refund window is 3 weeks from purchase.",
             "The refund window is 2 weeks from delivery."),
        ]:
            with self.subTest(policy=policy):
                claims = pilot(policy, " ".join([policy, changed, incomplete]))["claims"]
                self.assertEqual([c["verdict"] for c in claims],
                                 ["supported", "contradicted", "not_supported"])
                self.assertEqual(claims[1]["evidence"], claims[0]["evidence"])
                self.assertEqual(claims[2]["evidence"], [])

    def test_applicable_plans_and_conditions(self):
        policy = "Standard returns cost $5. Premium returns cost $0."
        for text, verdict in [("Premium returns cost $0.", "supported"),
                              ("Premium returns cost $5.", "contradicted"),
                              ("Returns cost $5.", "needs_review")]:
            self.assertEqual(pilot(policy, text)["claims"][0]["verdict"], verdict)
        self.assertEqual(pilot("Delivery costs $1 if sealed. Delivery costs $3 if opened.",
                               "Delivery costs $1 if sealed.")["claims"][0]["verdict"], "supported")

    def test_conflict_precedes_exact_match(self):
        for policy, answer in [
            ("Delivery costs $3. Delivery costs $0.", "Delivery costs $3."),
            ("Gift cards cannot be returned. Gift cards can be returned.", "All items can be returned."),
            ("All items can be returned. Gift cards cannot be returned.", "Gift cards can be returned."),
            ("A receipt is optional for returns. A receipt is required for returns.", RECEIPT["text"]),
        ]:
            with self.subTest(policy=policy):
                claim, = pilot(policy, answer)["claims"]
                self.assertEqual(claim["verdict"], "needs_review")
                self.assertEqual(" ".join(q["text"] for q in claim["evidence"]), policy)


class ChecklistTests(unittest.TestCase):
    def test_coverages(self):
        for cid, status in [("C09", "absent"), ("C10", "satisfied"),
                            ("C11", "contradicted"), ("C19", "satisfied")]:
            data = INPUTS[cid]
            result = check(**data, profile="extended")
            self.assertEqual(result["fact_statuses"], {"receipt": status})
            self.assertEqual(result["claims"], pilot(POLICY, data["answer"])["claims"])
        for draft in ("You do not need a receipt for returns.", "A receipt is not required for returns."):
            result = pilot(POLICY, draft, [RECEIPT])
            self.assertEqual(result["claims"][0]["verdict"], "contradicted")
            self.assertEqual(result["missing_fact_ids"], [])

    def test_ambiguity_and_order(self):
        for text in ("A receipt may be required for returns.",
                     RECEIPT["text"] + " A receipt is optional for returns."):
            r = pilot(POLICY, text, [RECEIPT])
            self.assertEqual(r["flags"], ["ambiguous_fact:receipt"])
            self.assertEqual(r["fact_statuses"]["receipt"], "ambiguous")
            self.assertEqual(r["missing_fact_ids"], [])
        shipping = dict(id="shipping", start=79, end=104, text=POLICY[79:104])
        r = pilot(POLICY, "Hi!", [shipping, RECEIPT])
        self.assertEqual(r["missing_fact_ids"], ["shipping", "receipt"])
        self.assertEqual(r["flags"], ["no_claims"])
        self.assertEqual(pilot(POLICY, "Hi!", [])["missing_fact_ids"], [])

    def test_fail_closed(self):
        for facts in ([RECEIPT, RECEIPT], [dict(RECEIPT, start=45)], [dict(RECEIPT, end=77)],
                      [dict(RECEIPT, text="Fake.")], [dict(RECEIPT, id="unknown")],
                      [dict(RECEIPT, id=" ")], [dict(RECEIPT, start=True)], [RECEIPT, {}], [None]):
            with self.subTest(facts=facts), self.assertRaises(InputError):
                pilot(POLICY, "Thanks!", facts)
        for policy in (POLICY.replace("30", "120"), POLICY.replace("30", "60")):
            with self.assertRaises(InputError):
                pilot(policy, "Hi!", [RECEIPT])

    def test_bad_checklist_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "facts.json"
            for raw, code in [("null", "invalid_checklist"), ("{", "invalid_checklist"),
                              (json.dumps([RECEIPT] * 2), "duplicate_fact")]:
                file.write_text(raw, encoding="utf-8")
                source = file.with_suffix(".txt")
                source.write_bytes(POLICY.encode())
                p = subprocess.run([sys.executable, "-m", "claimcheck", "check", source, source,
                                    "--profile", "extended", "--facts", file],
                                   cwd=CASES.parents[1], capture_output=True, text=True, timeout=10)
                self.assertEqual((p.returncode, p.stdout, p.stderr.strip()), (2, "", code))
