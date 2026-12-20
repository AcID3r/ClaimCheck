"""Exercise actual API failure responses, manual routing and recovery on synthetic data."""
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
from unittest.mock import patch

import httpx

from api import create_app
import claimcheck
import revisions
from service_store import ServiceStore, purge


async def run(path):
    tokens = {k: secrets.token_urlsafe(32) for k in ("main", "other")}
    app = create_app(path, {sha256(token.encode()).hexdigest():dict(actor="synthetic",
        workspace=workspace, roles=["agent","approver","reviewer"]) for workspace,token in tokens.items()})
    store = ServiceStore(path, "main", "test")
    def publish(value, seq):
        revision = store.create(f"Delivery costs ${value}.")
        comparison = store.compare(revision, {"fee":"Delivery costs $8."})
        store.approve(revision, comparison["report_id"], actor="synthetic")
        store.activate(revision, expected_seq=seq, actor="synthetic")
        return revision

    original = publish(8, 0)
    data = dict(policy_revision=original, draft_revision="demo", answer="Delivery costs $8.")
    evidence = dict(build=revisions.BUILD, timestamp=datetime.now(timezone.utc).isoformat())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://localhost") as client:
        async def post(action, payload, expected=200, workspace="main"):
            r = await client.post("/v1/"+action, json=dict(payload, policy_id="test"),
                                  headers={"Authorization":"Bearer "+tokens[workspace]})
            if r.status_code != expected:
                raise RuntimeError(f"Unexpected {action} status {r.status_code}")
            return r.json()
        for _ in range(98):
            decision = await post("checks", data)
        with patch.dict(claimcheck._VERIFIERS, {"extended":None}):
            evidence["outage"] = (await post("checks", data, 503))["code"]
        def stall(*args):
            sleep(3.25)
            raise RuntimeError("Synthetic delay")
        with patch.object(revisions, "_evaluate", stall):
            start = perf_counter()
            evidence["timeout"] = (await post("checks", data, 504))["code"]
            evidence["elapsed_to_timeout_s"] = round(perf_counter()-start, 3)
        evidence["alert"] = app.state.monitor.snapshot()
        if not evidence["alert"]["alert"] or not 2.9 <= evidence["elapsed_to_timeout_s"] <= 3.5:
            raise RuntimeError("Alert or deadline missed")
        second = publish(10, 1)
        changed = await post("checks", dict(data, policy_revision=second))
        control = {"disabled":True,"expected_seq":2,"expected_epoch":0}
        await post("operations/control", control)
        evidence["disabled"] = (await post("checks", dict(data,policy_revision=second),503))["code"]
        await post("revisions/activate",dict(policy_revision=original, expected_seq=2,rollback=True))
        await post("operations/control",dict(disabled=False,expected_seq=3,expected_epoch=1))
        fresh = await post("checks", data)
        evidence["verdicts"] = [r["result"]["claims"][0]["verdict"] for r in [decision,changed,fresh]]
        evidence["sequences"] = [r["activation_sequence"] for r in [decision,changed,fresh]]
        assert evidence["verdicts"] == ["supported","contradicted","supported"]
        assert evidence["sequences"] == [1,2,3]
        assert evidence["disabled"] == "manual_review_required"
        lookup = dict(check_id=fresh["check_id"])
        await post("decisions/read",lookup,404,"other")
        await post("checks",data,404,"other")
        await post("decisions/read",lookup)
        evidence["isolation_after_restore"] = "other workspace denied check and decision, original workspace allowed"
        with patch("service_store.cutoff",return_value="2100-01-01T00:00:00+00:00"):
            evidence["expired_test_decisions"] = purge(path)
        await post("decisions/read",lookup,404)
        assert evidence["expired_test_decisions"] == 100
        with patch("monitoring.monotonic",return_value=10**12):
            assert not app.state.monitor.snapshot()["alert"]
        evidence["alert_clear_simulated"] = True
    return evidence


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        report = asyncio.run(run(Path(tmp)/"recovery.sqlite3"))
        output = json.dumps(report, indent=2)
        (Path(__file__).parent/"documents"/"recovery-results.json").write_text(output+"\n",encoding="utf-8")
        print(output)
