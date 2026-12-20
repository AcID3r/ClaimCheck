import asyncio
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

try:
    import fastapi
    import httpx
except ImportError as exc:
    raise unittest.SkipTest("Install requirements-api.txt for C2 tests") from exc

import api
import claimcheck
import revisions
import service_store


class InProcessClient:
    """Exercise HTTP requests, validation, response encoding and the ASGI lifespan."""
    def __init__(self, app):
        self.runner = asyncio.Runner()
        self.lifespan = app.router.lifespan_context(app)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                        base_url="http://127.0.0.1")

    def __enter__(self):
        self.runner.run(self.lifespan.__aenter__())
        return self

    def __exit__(self, *args):
        self.runner.run(self.client.aclose())
        self.runner.run(self.lifespan.__aexit__(*args))
        self.runner.close()

    def post(self, path, **options):
        response = self.runner.run(self.client.post(path, **options))
        return response.status_code, response.headers, response.content

    def get(self, path):
        return self.runner.run(self.client.get(path))



class ApiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "service.sqlite3"
        self.tokens = {}
        self.identities = {}
        for workspace in ("alpha", "beta"):
            for role in ("agent", "reviewer", "editor", "approver", "custodian"):
                token = secrets.token_urlsafe(32)
                self.tokens[workspace, role] = token
                self.identities[hashlib.sha256(token.encode()).hexdigest()] = {
                    "workspace": workspace, "actor": role + "-1", "roles": [role]}
        self.client = self.enterContext(InProcessClient(api.create_app(self.db, self.identities)))
        self.policy = "Shipping costs $5. A receipt is required for returns."
        self.body = dict(policy_id="returns", reference=self.policy,
                         facts=[dict(id="receipt", start=19, end=len(self.policy), text=self.policy[19:])],
                         checklists={"returns": ["receipt"]})
        self.revision = self.publish(self.body, 0)
        self.request = dict(policy_id="returns", policy_revision=self.revision,
                            draft_revision="d1", answer="Shipping costs $5.", checklist_id="returns")

    def post(self, action, role, payload, status=200, workspace="alpha", client=None):
        actual, headers, content = (client or self.client).post(
            "/v1/" + action, content=json.dumps(payload).encode(),
            headers={"Authorization": "Bearer " + self.tokens[workspace, role],
                     "Content-Type": "application/json"})
        self.assertEqual(actual, status, (action, content))
        self.assertEqual(headers["cache-control"], "no-store")
        if status >= 400:
            self.assertEqual(set(json.loads(content)), {"code", "request_id"})
        return json.loads(content) if status != 204 else None

    def publish(self, body, seq, workspace="alpha"):
        rev = self.post("revisions/create", "editor", body, 201, workspace)["policy_revision"]
        info = dict(policy_id=body["policy_id"], policy_revision=rev)
        report = self.post("revisions/compare", "editor",
                           dict(info, probes={"fee": "Shipping costs $5."}), workspace=workspace)
        self.assertEqual(report, self.post("revisions/report", "approver",
            dict(policy_id=body["policy_id"], report_id=report["report_id"]), workspace=workspace))
        self.post("revisions/approve", "approver", dict(info, report_id=report["report_id"]),
                  workspace=workspace)
        self.post("revisions/activate", "approver", dict(info, expected_seq=seq), workspace=workspace)
        return rev

    def test_launcher_configuration(self):
        with patch.dict(os.environ, {"CLAIMCHECK_DB": str(self.db),
                                     "CLAIMCHECK_IDENTITIES": json.dumps(self.identities)}):
            with InProcessClient(api.configured_app()) as server:
                self.post("checks", "agent", self.request, client=server)
            for bad in ("{}", "invalid", '{"bad":{}}'):
                os.environ["CLAIMCHECK_IDENTITIES"] = bad
                with self.assertRaisesRegex(RuntimeError, "Invalid or missing"):
                    api.configured_app()

    def test_manual_route_survives_restart_and_blocks_late_saves(self):
        query = {"policy_id": "returns"}
        store = service_store.ServiceStore(self.db, "alpha", "returns")
        metadata, result = store.prepare(api.Check(**self.request))
        control = dict(query, disabled=True, expected_seq=1, expected_epoch=0)
        self.post("operations/control", "agent", control, 403)
        self.post("operations/control", "approver", control, 404, "beta")
        self.post("operations/control", "approver", control)
        self.post("operations/control", "approver", control, 409)
        with InProcessClient(api.create_app(self.db, self.identities)) as reopened:
            self.post("checks", "agent", self.request, 503, client=reopened)
            self.post("review/version", "agent", query, 503, client=reopened)
            state = self.post("operations/status", "approver", query, client=reopened)
            self.assertTrue(state["disabled"])
            self.assertEqual(state["epoch"], 1)
        self.post("operations/control", "approver", dict(control, disabled=False, expected_epoch=1))
        with self.assertRaisesRegex(claimcheck.InputError, "manual_review_required"):
            store.save(metadata, result, time.monotonic()+10)
        self.assertEqual(self.post("checks", "agent", self.request)["service_epoch"], 2)
        self.assertEqual(self.post("operations/status", "approver", query, workspace="beta")["epoch"], 0)

    def test_oversized_revision_created_outside_service(self):
        store = revisions.RevisionStore(self.db, "alpha", "outside")
        revision = store.create("X" * 100001)
        report = store.compare(revision, {"example": "Test."})
        store.approve(revision, report["report_id"], actor="local")
        store.activate(revision, expected_seq=0, actor="local")
        self.post("checks", "agent", dict(policy_id="outside", policy_revision=revision,
                                         answer="Test.", draft_revision="d1"), 413)

    def test_authentication_and_roles(self):
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            self.assertEqual(self.client.post("/v1/checks", headers=headers)[0], 401)
        for action, role in [("checks", "reviewer"), ("revisions/approve", "editor"),
                             ("revisions/activate", "agent"), ("revisions/create", "approver"),
                             ("decisions/read", "agent"), ("decisions/delete", "reviewer")]:
            self.post(action, role, {}, 403)
        for field in ("workspace", "actor", "roles"):
            self.post("checks", "agent", {**self.request, field: "beta"}, 422)

    def test_pinned_check_and_decision(self):
        result = self.post("checks", "agent", dict(self.request, result_schema="2.0",
                                                   profile_revision=self.revision))
        for key in ("policy_revision", "profile_revision", "checklist_revision", "bundle_id"):
            self.assertEqual(result[key], self.revision)
        self.assertEqual(result["draft_revision"], "d1")
        self.assertEqual(result["checker_build"], revisions.BUILD)
        self.assertEqual(result["result"]["missing_fact_ids"], ["receipt"])
        self.assertEqual(result["result"]["claims"][0]["finding_id"], result["finding_ids"][0])
        self.assertIn("receipt", result["missing_finding_ids"])
        key = dict(check_id=result["check_id"], policy_id="returns")
        record = self.post("decisions/read", "reviewer", key)
        self.assertEqual(record["verdicts"], ["supported"])
        self.assertNotIn("result", record)
        self.post("decisions/delete", "custodian", key, 204)
        self.post("decisions/read", "reviewer", key, 404)

    def test_workspace_and_policy_boundaries(self):
        self.publish(self.body, 0, "beta")
        result = self.post("checks", "agent", self.request)
        key = dict(policy_id="returns", check_id=result["check_id"])
        self.post("checks", "agent", self.request, 404, "beta")
        self.post("revisions/inspect", "editor", dict(policy_id="returns",
                  policy_revision=self.revision), 404, "beta")
        self.post("decisions/read", "reviewer", key, 404, "beta")
        self.post("decisions/delete", "custodian", key, 404, "beta")
        self.post("decisions/read", "reviewer", dict(key, policy_id="other"), 404)
        self.post("decisions/read", "reviewer", key)

    def test_revision_and_configuration_errors(self):
        for update, status in [({"policy_revision": "missing"}, 404), ({"profile_revision": "older"}, 409),
                               ({"answer": " "}, 422), ({"result_schema": "1.0"}, 422),
                               ({"checklist_id": "unknown"}, 422)]:
            self.post("checks", "agent", dict(self.request, **update), status)
        with patch.dict(claimcheck._VERIFIERS, {"extended": None}):
            self.post("checks", "agent", self.request, 503)
        revision = self.publish(dict(self.body, expires_at="2099-01-01T00:00:00Z"), 1)
        self.post("checks", "agent", self.request, 409)
        with patch.object(revisions, "_now", return_value="2100-01-01T00:00:00+00:00"):
            self.post("checks", "agent", dict(self.request, policy_revision=revision), 409)

    def test_policy_context_and_switch(self):
        query = dict(policy_id="returns")
        context = self.post("review/context", "agent", query)
        self.assertEqual(context["policy_revision"], self.revision)
        self.assertEqual(context["passages"][1]["text"], self.policy[19:])
        self.assertEqual(context["checklists"], {"returns": ["receipt"]})
        self.post("review/context", "agent", query, 404, "beta")
        self.post("review/context", "reviewer", query, 403)
        new = self.publish(self.body, 1)
        self.assertEqual(self.post("review/version", "agent", query),
                         dict(policy_revision=new, activation_sequence=2, service_epoch=0))

    def test_feedback_is_scoped_immutable_and_expiring(self):
        data = self.post("checks", "agent", self.request)
        key = dict(policy_id="returns", check_id=data["check_id"])
        route = "checks/" + key["check_id"] + "/feedback"
        original = self.post("decisions/read", "reviewer", key)
        feedback = dict(policy_id="returns", finding_id=data["finding_ids"][0],
                        label="correct", explanation="Evidence matches the finding.")
        self.post(route, "agent", feedback, 403)
        self.post(route, "reviewer", feedback, 404, "beta")
        self.post(route, "reviewer", dict(feedback, explanation="Private customer content"), 422)
        self.post(route, "reviewer", dict(feedback, label="other"), 422)
        other = self.post("checks", "agent", self.request)
        self.post(route, "reviewer", dict(feedback, finding_id=other["finding_ids"][0]), 404)
        first = self.post(route, "reviewer", feedback, 201)
        second = self.post(route, "reviewer", dict(feedback, label="unclear",
            explanation="The policy needs clarification."), 201)
        third = self.post(route, "reviewer", dict(feedback,
            finding_id=data["missing_finding_ids"]["receipt"]), 201)
        records = self.post("decisions/feedback", "reviewer", key)["corrections"]
        self.assertEqual([x["correction_id"] for x in records],
                         [x["correction_id"] for x in [first, second, third]])
        self.assertEqual(original, self.post("decisions/read", "reviewer", key))
        self.assertEqual(other["result"]["claims"][0]["verdict"],
                         self.post("checks", "agent", self.request)["result"]["claims"][0]["verdict"])
        with patch.object(service_store, "cutoff", return_value="2100-01-01T00:00:00+00:00"):
            self.post(route, "reviewer", feedback, 404)
            service_store.purge(self.db)
        self.post("decisions/feedback", "reviewer", key, 404)
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM corrections").fetchone()[0], 0)

    def test_feedback_delete(self):
        data = self.post("checks", "agent", self.request)
        self.post("checks/" + data["check_id"] + "/feedback", "reviewer",
                  dict(policy_id="returns", finding_id=data["finding_ids"][0],
                       label="correct", explanation="Evidence matches the finding."), 201)
        self.post("decisions/delete", "custodian", dict(policy_id="returns", check_id=data["check_id"]), 204)
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM corrections").fetchone()[0], 0)

    def test_assets_and_demo_isolation(self):
        for path in ("/", "/ui/review.css", "/ui/review.js"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
            self.assertTrue(response.read())
        self.assertEqual(self.client.post("/demo-session", headers={"X-ClaimCheck-Demo": "1"})[0], 404)

    def test_limits_and_duplicate_ids(self):
        self.post("checks", "agent", dict(self.request, answer="🚀" * 5000))
        self.post("checks", "agent", dict(self.request, answer="a" * 5001), 413)
        self.post("revisions/create", "editor", dict(policy_id="size", reference="x" * 100000), 201)
        self.post("revisions/create", "editor", dict(policy_id="size", reference="x" * 100001), 413)
        self.post("revisions/create", "editor", dict(self.body, facts=self.body["facts"] * 2), 422)
        self.post("revisions/create", "editor", dict(self.body, checklists={"a": ["receipt"] * 2}), 422)
        for count, status in [(50, 201), (51, 413)]:
            words = [f"Fact {i}." for i in range(count)]
            policy = " ".join(words)
            facts = [dict(id=f"f{i}", text=w, start=policy.index(w), end=policy.index(w) + len(w))
                     for i, w in enumerate(words)]
            self.post("revisions/create", "editor", dict(policy_id="facts", reference=policy,
                      facts=facts, checklists={"all": [f["id"] for f in facts]}), status)

    def test_json_and_transport_errors(self):
        headers = {"Authorization": "Bearer " + self.tokens["alpha", "agent"],
                   "Content-Type": "application/json"}
        for raw, code in [(b"{", 400), (b'{"a":1,"a":2}', 400), (b"x" * (api.MAX_BYTES + 1), 413)]:
            self.assertEqual(self.client.post("/v1/checks", headers=headers, content=raw)[0], code)

    def test_no_sensitive_output_and_expiry(self):
        marker = "PRIVATE-MARKER-867"
        with self.assertLogs("claimcheck.api", level="INFO") as logs:
            result = self.post("checks", "agent", dict(self.request, answer=marker))
            error = self.post("checks", "agent", dict(self.request, draft_revision=marker + "!"), 422)
        for text in (" ".join(logs.output), json.dumps(error)):
            self.assertNotIn(marker, text)
            self.assertNotIn(self.tokens["alpha", "agent"], text)
            self.assertNotIn(self.policy, text)
        self.assertNotIn(marker.encode(), self.db.read_bytes())
        key = dict(policy_id="returns", check_id=result["check_id"])
        self.assertEqual(service_store.purge(self.db), 0)
        with patch.object(service_store, "cutoff", return_value="2100-01-01T00:00:00+00:00"):
            self.post("decisions/read", "reviewer", key, 404)
            self.assertEqual(service_store.purge(self.db), 1)
        self.post("decisions/read", "reviewer", key, 404)
        self.post("checks", "agent", self.request)

    def test_partial_result_and_timeout_never_persist(self):
        original = revisions._evaluate
        for fault in ("empty", "bad_quote", "missing_status"):
            def broken(*args):
                result = original(*args)
                if fault == "empty":
                    result["claims"] = []
                elif fault == "bad_quote":
                    result["claims"][0]["evidence"][0]["end"] = 1
                else:
                    result.pop("fact_statuses")
                return result
            with patch.object(revisions, "_evaluate", broken):
                self.post("checks", "agent", self.request, 500)

        def slow(*args):
            time.sleep(.15)
            return original(*args)
        with InProcessClient(api.create_app(self.db, self.identities, timeout=.04)) as client:
            with patch.object(revisions, "_evaluate", slow):
                self.post("checks", "agent", self.request, 504, client=client)
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM decisions").fetchone()[0], 0)
