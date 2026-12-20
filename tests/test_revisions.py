from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Barrier
import unittest
from unittest.mock import patch

import claimcheck
import revisions
from revisions import RevisionStore, InputError


OLD = claimcheck._RETURNS_POLICY
NEW = OLD.replace("30", "120")
RECEIPT = "A receipt is required for returns."
ALIAS = "You need a receipt for returns."
ANSWER = OLD[:43]


def bindings(policy):
    start = policy.index(RECEIPT)
    return dict(facts=[dict(id="receipt", text=RECEIPT, start=start, end=start + len(RECEIPT))],
                checklists={"returns": ["receipt"]}, equivalents={ALIAS: "receipt"})


class RevisionTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "local.sqlite3"
        self.store = RevisionStore(self.path, "shop", "returns")

    def approve(self, policy, **options):
        revision = self.store.create(policy, **options)
        report = self.store.compare(revision, {"deadline": ANSWER, "receipt": ALIAS})
        self.store.approve(revision, report["report_id"], actor="approver")
        return revision

    def test_lifecycle_and_validation(self):
        store = self.store
        with self.assertRaisesRegex(InputError, "invalid_fact"):
            store.create(NEW, **bindings(OLD))
        old = store.create(OLD, **bindings(OLD))
        self.assertEqual(store.inspect(old)["state"], "draft")
        with self.assertRaisesRegex(InputError, "no_active_revision"):
            store.check(ANSWER, draft_revision="d")
        with self.assertRaisesRegex(InputError, "not_activatable"):
            store.activate(old, expected_seq=0, actor="owner")
        with self.assertRaisesRegex(InputError, "empty_comparison"):
            store.compare(old, {})
        with self.assertRaisesRegex(InputError, "unknown_report"):
            store.approve(old, "fake", actor="owner")
        report = store.compare(old, {"initial": ANSWER})
        store.approve(old, report["report_id"], actor="owner")
        self.assertEqual(store.inspect(old)["state"], "approved")
        with self.assertRaisesRegex(InputError, "never_active"):
            store.activate(old, expected_seq=0, actor="owner", rollback=True)
        store.activate(old, expected_seq=0, actor="owner")
        self.assertEqual(store.inspect(old)["state"], "active")
        copy = store.inspect(old)
        copy["facts"].clear()
        self.assertEqual(len(store.inspect(old)["facts"]), 1)
        new = store.create(NEW, **bindings(NEW))
        with self.assertRaisesRegex(InputError, "invalid_comparison"):
            store.approve(new, report["report_id"], actor="owner")
        report = store.compare(new, {"deadline": ANSWER, "receipt": ALIAS})
        row = report["rows"][0]
        self.assertEqual(row["before"]["claims"][0]["verdict"], "supported")
        self.assertEqual(row["after"]["claims"][0]["verdict"], "contradicted")
        self.assertEqual(report["rows"][-1]["after"]["claims"][0]["evidence"], [[45, 79]])
        self.assertEqual(store.report(report["report_id"]), report)

    def test_live_switch_and_rollback(self):
        store = self.store
        old = self.approve(OLD, **bindings(OLD))
        store.activate(old, expected_seq=0, actor="owner")
        new = self.approve(NEW, **bindings(NEW))
        ready, resume = Event(), Event()
        evaluate = revisions._evaluate

        def paused(*args):
            ready.set()
            if not resume.wait(10):
                raise AssertionError("Snapshot evaluation did not resume")
            return evaluate(*args)

        with ThreadPoolExecutor(1) as pool, patch.object(revisions, "_evaluate", paused):
            pending = pool.submit(store.check, ANSWER, draft_revision="d1", checklist="returns")
            try:
                self.assertTrue(ready.wait(5))
                store.activate(new, expected_seq=1, actor="owner")
            finally:
                resume.set()
            original = pending.result(timeout=5)
        self.assertEqual(original["policy_revision"], old)
        self.assertEqual(original["activation_sequence"], 1)
        self.assertEqual(original["result"]["claims"][0]["verdict"], "supported")
        self.assertEqual(original["result"]["missing_fact_ids"], ["receipt"])
        self.assertEqual(store.inspect(old)["state"], "retired")
        current = store.check(ANSWER, draft_revision="d2")
        self.assertEqual(current["result"]["claims"][0]["verdict"], "contradicted")
        self.assertEqual(current["policy_revision"], new)
        self.assertEqual(store.check(ALIAS, draft_revision="d3", checklist="returns")
                         ["result"]["claims"][0]["evidence"][0]["start"], 45)
        saved = store.decision(current["check_id"])
        store.activate(old, expected_seq=2, actor="owner", rollback=True)
        reopened = RevisionStore(self.path, "shop", "returns")
        restored = reopened.check(ANSWER, draft_revision="d4")
        self.assertEqual(restored["activation_sequence"], 3)
        self.assertEqual(restored["policy_revision"], old)
        self.assertEqual(restored["result"]["claims"][0]["verdict"], "supported")
        self.assertEqual(reopened.decision(current["check_id"]), saved)
        self.assertEqual(saved["verdicts"], ["contradicted"])
        self.assertEqual([r["revision"] for r in reopened.history()], [old, new, old])
        self.assertEqual(reopened.history()[-1]["action"], "rollback")
        self.assertEqual(reopened.inspect(new)["state"], "retired")
        with self.assertRaisesRegex(InputError, "stale_activation"):
            reopened.activate(new, expected_seq=1, actor="owner", rollback=True)

    def test_two_writers_and_stale_comparison(self):
        ids = [self.approve(text) for text in (OLD, NEW)]
        other = self.store.create("Delivery costs $5.")
        comparison = self.store.compare(other, {"fee": "Delivery costs $5."})
        gate = Barrier(2)

        def switch(revision):
            gate.wait(timeout=5)
            try:
                return self.store.activate(revision, actor="owner", expected_seq=0)
            except InputError as e:
                return str(e)

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(switch, ids), [1, "stale_activation"])
        self.assertEqual(len(self.store.history()), 1)
        loser = next(i for i in ids if i != self.store.history()[0]["revision"])
        with self.assertRaisesRegex(InputError, "stale_comparison"):
            self.store.activate(loser, expected_seq=1, actor="owner")
        with self.assertRaisesRegex(InputError, "stale_comparison"):
            self.store.approve(other, comparison["report_id"], actor="owner")

    def test_scope_and_metadata(self):
        revision = self.approve(OLD)
        self.store.activate(revision, expected_seq=0, actor="owner")
        result = self.store.check(ALIAS, draft_revision="d1")
        self.assertEqual(result["result"]["claims"][0]["verdict"], "not_supported")
        self.assertEqual(claimcheck.check(OLD, ALIAS, profile="extended")["claims"][0]["verdict"],
                         "supported")
        with self.assertRaisesRegex(InputError, "unknown_checklist"):
            self.store.check(ALIAS, draft_revision="d1", checklist="returns")
        other = RevisionStore(self.path, "other", "returns")
        self.assertFalse(other.history())
        with self.assertRaisesRegex(InputError, "unknown_revision"):
            other.inspect(revision)
        with self.assertRaisesRegex(InputError, "unknown_check"):
            other.decision(result["check_id"])
        saved = self.store.decision(result["check_id"])
        self.assertNotIn(ALIAS, json.dumps(saved))
        self.assertNotIn(ALIAS.encode(), self.path.read_bytes())
        for key in ("checker_build", "profile_revision", "policy_revision", "schema_version"):
            self.assertEqual(saved[key], result[key])

    def test_invalid_bindings(self):
        for option, value in [("equivalents", {"You do not need a receipt for returns.": "receipt"}),
                              ("checklists", {"bad": ["missing"]}),
                              ("checklists", {"bad": ["receipt", "receipt"]}),
                              ("profile", "core"), ("effective_at", "yesterday")]:
            with self.subTest(field=option), self.assertRaises(InputError):
                self.store.create(OLD, **{**bindings(OLD), option: value})

    def test_time_and_build_guards(self):
        revision = self.approve(OLD, effective_at="2099-01-01T00:00:00Z")
        with self.assertRaisesRegex(InputError, "inactive_revision"):
            self.store.activate(revision, actor="owner", expected_seq=0)
        live = self.approve(NEW, expires_at="2099-01-01T00:00:00Z")
        self.store.activate(live, actor="owner", expected_seq=0)
        with patch.object(revisions, "BUILD", "changed"), self.assertRaisesRegex(InputError, "build_mismatch"):
            self.store.check(ANSWER, draft_revision="d")
        with patch.object(revisions, "_now", return_value="2100-01-01T00:00:00+00:00"):
            with self.assertRaisesRegex(InputError, "inactive_revision"):
                self.store.check(ANSWER, draft_revision="d")
