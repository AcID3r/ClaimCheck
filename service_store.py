"""Local HTTP adapter for the C1 snapshot store. Keep draft content out of SQLite."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from time import monotonic
from uuid import uuid4

import claimcheck
import revisions
from policy_rules import InputError

MAX_POLICY = 100_000
MAX_ANSWER = 5_000
MAX_FACTS = 50
RETENTION = timedelta(days=30)


def limits(body):
    if (len(body["reference"]) > MAX_POLICY or len(body["facts"]) > MAX_FACTS
            or any(len(ids) > MAX_FACTS for ids in body["checklists"].values())):
        raise InputError("limit_exceeded")


def _valid_span(span, text):
    i, j = span["start"], span["end"]
    return (type(i) is type(j) is int and 0 <= i < j <= len(text)
            and span["text"] == text[i:j])


def _complete(body, answer, checklist, result):
    extended = body["profile"] == "extended"
    if result["schema_version"] != ("2.0" if extended else "1.0"):
        return False
    spans = list(claimcheck._extract(answer, extended))
    claims = [s for kind, s in spans if kind != "ignored"]
    ignored = [s for kind, s in spans if kind == "ignored"]
    if not isinstance(result["claims"], list) or len(result["claims"]) != len(claims):
        return False
    verdicts = {"supported", "not_supported"}
    if extended:
        verdicts.update(("needs_review", "contradicted"))
        ids = body["checklists"].get(checklist, [])
        statuses = result["fact_statuses"]
        if (result["ignored"] != ignored or not isinstance(statuses, dict) or set(statuses) != set(ids)
                or not set(statuses.values()) <= {"satisfied", "absent", "contradicted", "ambiguous"}
                or result["missing_fact_ids"] != [i for i in ids if statuses[i] == "absent"]
                or result["flags"] != (([] if claims else ["no_claims"]) +
                                        ["ambiguous_fact:" + i for i in ids if statuses[i] == "ambiguous"])):
            return False
    for actual, expected in zip(result["claims"], claims):
        if not _valid_span(actual, answer) or any(actual[k] != v for k, v in expected.items()):
            return False
        verdict, quotes = actual["verdict"], actual["evidence"]
        if (verdict not in verdicts or not isinstance(actual["reason"], str)
                or not actual["reason"].strip() or not isinstance(quotes, list)
                or any(not _valid_span(q, body["reference"]) for q in quotes)
                or (verdict in ("supported", "contradicted") and not quotes)
                or (verdict == "not_supported" and quotes)):
            return False
    return True


def cutoff():
    return (datetime.now(timezone.utc) - RETENTION).isoformat()


def purge(path):
    """Service-owned database only. Sweep all workspaces including idle ones."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        return db.execute("DELETE FROM decisions WHERE json_extract(metadata,'$.stamp') <= ?",
                          (cutoff(),)).rowcount


class ServiceStore(revisions.RevisionStore):
    def initialize_feedback(self):
        with self._db(True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS service_events(
                scope TEXT, epoch INTEGER, disabled INTEGER, actor TEXT, stamp TEXT, seq INTEGER,
                PRIMARY KEY(scope,epoch))""")
            db.execute("""CREATE TABLE IF NOT EXISTS corrections(
                scope TEXT, check_id TEXT, finding_id TEXT, correction_id TEXT,
                actor TEXT, label TEXT, explanation TEXT, stamp TEXT,
                PRIMARY KEY(scope,correction_id),
                FOREIGN KEY(scope,check_id) REFERENCES decisions ON DELETE CASCADE)""")

    def _control(self, db):
        row = db.execute("SELECT epoch,disabled FROM service_events WHERE scope=? ORDER BY epoch DESC LIMIT 1",
                         (self.scope,)).fetchone()
        return tuple(row) if row else (0, 0)

    def _enabled(self, db):
        epoch, disabled = self._control(db)
        if disabled:
            raise InputError("manual_review_required")
        return epoch

    def control(self, disabled, expected_seq, expected_epoch, actor):
        with self._db(True) as db:
            seq, revision = self._head(db)
            epoch, current = self._control(db)
            if not revision:
                raise InputError("no_active_revision")
            if expected_seq != seq or expected_epoch != epoch or disabled == bool(current):
                raise InputError("stale_control")
            if not disabled:
                body = self._load(db, revision)
                self._available(body)
                limits(body)
                revisions._bindings(body)
            db.execute("INSERT INTO service_events VALUES(?,?,?,?,?,?)",
                       (self.scope, epoch+1, int(disabled), actor, revisions._now(), seq))
        return dict(disabled=disabled, epoch=epoch+1, activation_sequence=seq)

    def control_status(self):
        with self._db() as db:
            epoch, disabled = self._control(db)
            return dict(disabled=bool(disabled), epoch=epoch, activation_sequence=self._head(db)[0])

    def context(self, *, version_only=False):
        with self._db() as db:
            epoch = self._enabled(db)
            seq, revision = self._head(db)
            if not revision:
                raise InputError("no_active_revision")
            body = self._load(db, revision)
            self._available(body)
        limits(body)
        version = dict(policy_revision=revision, activation_sequence=seq, service_epoch=epoch)
        if version_only:
            return version
        return dict(version, profile=body["profile"], reference=body["reference"],
                    passages=list(claimcheck._spans(body["reference"])),
                    facts=body["facts"], checklists=body["checklists"])

    def feedback(self, check_id, finding_id, actor, label, explanation):
        with self._db(True) as db:
            row = db.execute("SELECT metadata FROM decisions WHERE scope=? AND check_id=?",
                             (self.scope, check_id)).fetchone()
            if not row or (data := json.loads(row[0]))["stamp"] <= cutoff():
                raise InputError("unknown_check")
            if (finding_id not in data.get("finding_ids", []) and
                    finding_id not in data.get("missing_finding_ids", {}).values()):
                raise InputError("unknown_finding")
            correction_id = uuid4().hex
            db.execute("INSERT INTO corrections VALUES(?,?,?,?,?,?,?,?)",
                       (self.scope, check_id, finding_id, correction_id, actor,
                        label, explanation, revisions._now()))
        return {"correction_id": correction_id, "check_id": check_id, "finding_id": finding_id}

    def corrections(self, check_id):
        self.read_decision(check_id)
        with self._db() as db:
            return [dict(row) for row in db.execute(
                """SELECT finding_id, correction_id, label, explanation, stamp FROM corrections
                   WHERE scope=? AND check_id=? ORDER BY stamp""", (self.scope, check_id))]

    def prepare(self, request):
        # Resolve the requested version and active sequence in the SAME read transaction.
        with self._db() as db:
            epoch = self._enabled(db)
            revision = request.policy_revision
            body = self._load(db, revision)
            seq, active = self._head(db)
            if active != revision:
                raise InputError("stale_revision")
            self._available(body)
        limits(body)
        if len(request.answer) > MAX_ANSWER:
            raise InputError("limit_exceeded")
        if request.profile_revision is not None and request.profile_revision != revision:
            raise InputError("stale_revision")
        schema = claimcheck._configuration(body["profile"], "en", None)[0]
        if request.result_schema is not None and request.result_schema != schema:
            raise InputError("incompatible_schema")
        result = revisions._evaluate(body, request.answer, request.checklist_id)
        if not _complete(body, request.answer, request.checklist_id, result):
            raise RuntimeError("incomplete")
        workspace, policy_id = json.loads(self.scope)
        check_id = uuid4().hex
        findings = []
        for position, claim in enumerate(result["claims"]):
            claim["finding_id"] = f"{check_id}-{position}"
            findings.append(claim["finding_id"])
        missing = {name: f"{check_id}-m{i}" for i, name in enumerate(result.get("missing_fact_ids", []))}
        metadata = dict(check_id=check_id, workspace=workspace, policy_id=policy_id,
                        policy_revision=revision, bundle_id=revision, activation_sequence=seq,
                        draft_revision=request.draft_revision, profile=body["profile"],
                        profile_revision=revision, rule_revision=revision, checklist_id=request.checklist_id,
                        checklist_revision=revision if request.checklist_id else None, language="en",
                        checker_build=body["build"], schema_version=schema, stamp=revisions._now(),
                        finding_ids=findings, missing_finding_ids=missing, service_epoch=epoch)
        return metadata, result

    def save(self, metadata, result, deadline):
        with self._db(True) as db:
            if metadata["service_epoch"] != self._enabled(db):
                raise InputError("manual_review_required")
            db.execute("INSERT INTO decisions VALUES(?,?,?,?,?)",
                       (self.scope, metadata["check_id"], metadata["activation_sequence"],
                        json.dumps(metadata), json.dumps([c["verdict"] for c in result["claims"]])))
            if monotonic() >= deadline:
                raise TimeoutError()

    def read_decision(self, check_id):
        record = self.decision(check_id)
        if record["stamp"] <= cutoff():
            raise InputError("unknown_check")
        return record

    def delete_decision(self, check_id):
        with self._db(True) as db:
            if not db.execute("DELETE FROM decisions WHERE scope=? AND check_id=?",
                              (self.scope, check_id)).rowcount:
                raise InputError("unknown_check")
