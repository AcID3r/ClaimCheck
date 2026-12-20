"""Local, file-backed policy revision history. No server or global active policy."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

import claimcheck as engine
from policy_rules import InputError, parse


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


BUILD = _digest([Path(__file__).with_name(name).read_text(encoding="utf-8")
                 for name in ("claimcheck.py", "policy_rules.py", "revisions.py")])


def _name(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise InputError("invalid_identifier")
    return value


def _time(value):
    try:
        instant = datetime.fromisoformat(value)
        if instant.tzinfo is None:
            raise ValueError()
        return instant.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError) as exc:
        raise InputError("invalid_timestamp") from exc


def _bindings(bundle):
    text = bundle["reference"]
    engine._validate(text, "reference")
    engine._configuration(bundle["profile"], "en", None)
    facts, lists, aliases = (bundle[k] for k in ("facts", "checklists", "equivalents"))
    if not isinstance(facts, list) or not isinstance(lists, dict) or not isinstance(aliases, dict):
        raise InputError("invalid_bindings")
    if bundle["profile"] == "core" and (facts or lists or aliases):
        raise InputError("extended_only")
    index = {}
    for span in engine._spans(text):
        index.setdefault(engine._key(span["text"]), span)
    registered = {}
    for fact in facts:
        if not isinstance(fact, dict) or not isinstance(fact.get("text"), str):
            raise InputError("invalid_fact")
        name = _name(fact.get("id"))
        source = index.get(engine._key(fact["text"]))
        if not source or name in registered:
            raise InputError("invalid_fact")
        registered[name] = source
    engine.validate_facts(facts, registered)
    for label, ids in lists.items():
        _name(label)
        if not isinstance(ids, list) or not ids or any(_name(i) not in registered for i in ids):
            raise InputError("invalid_checklist")
        if len(set(ids)) != len(ids):
            raise InputError("duplicate_fact")
    rules = []
    for wording, name in aliases.items():
        if _name(name) not in registered:
            raise InputError("unknown_fact")
        target = registered[name]["text"]
        a, b = parse(engine._key(_name(wording))), parse(engine._key(target))
        if a and b and a != b:
            raise InputError("conflicting_equivalence")
        rules.append((wording, target))
    engine._resolve_rules("en", text, index, rules)
    return registered, rules


def _evaluate(bundle, answer, checklist):
    registered, rules = _bindings(bundle)
    facts = None
    if checklist is not None:
        if _name(checklist) not in bundle["checklists"]:
            raise InputError("unknown_checklist")
        facts = [dict(id=i, **registered[i]) for i in bundle["checklists"][checklist]]
    return engine._run(bundle["reference"], answer, bundle["profile"], "en", None, facts,
                       bindings=(registered, rules))


def _summary(result):
    return {"claims": [{"span": [c["start"], c["end"]], "verdict": c["verdict"],
                        "evidence": [[q["start"], q["end"]] for q in c["evidence"]]}
                       for c in result["claims"]],
            "flags": result.get("flags", []), "facts": result.get("fact_statuses", {}),
            "missing": result.get("missing_fact_ids", [])}


class RevisionStore:
    """One scoped view over a SQLite file. Each operation uses its own connection."""

    def __init__(self, path, workspace, policy_id):
        self.path = Path(path).resolve()
        self.scope = json.dumps([_name(workspace), _name(policy_id)])
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS bundles(
                    scope TEXT, revision TEXT, body TEXT NOT NULL, created TEXT NOT NULL,
                    PRIMARY KEY(scope, revision));
                CREATE TABLE IF NOT EXISTS comparisons(
                    scope TEXT, report_id TEXT, revision TEXT, base_seq INTEGER,
                    report TEXT NOT NULL, PRIMARY KEY(scope, report_id),
                    FOREIGN KEY(scope, revision) REFERENCES bundles);
                CREATE TABLE IF NOT EXISTS approvals(
                    scope TEXT, revision TEXT, report_id TEXT, actor TEXT, stamp TEXT,
                    PRIMARY KEY(scope, revision), FOREIGN KEY(scope, report_id) REFERENCES comparisons,
                    FOREIGN KEY(scope, revision) REFERENCES bundles);
                CREATE TABLE IF NOT EXISTS activations(
                    scope TEXT, seq INTEGER, revision TEXT, actor TEXT, stamp TEXT, action TEXT,
                    PRIMARY KEY(scope, seq), FOREIGN KEY(scope, revision) REFERENCES approvals);
                CREATE TABLE IF NOT EXISTS decisions(
                    scope TEXT, check_id TEXT, seq INTEGER, metadata TEXT, outcomes TEXT,
                    PRIMARY KEY(scope, check_id), FOREIGN KEY(scope, seq) REFERENCES activations);
            """)

    @contextmanager
    def _db(self, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    def _head(self, db):
        row = db.execute("SELECT seq,revision FROM activations WHERE scope=? ORDER BY seq DESC LIMIT 1",
                         (self.scope,)).fetchone()
        return tuple(row) if row else (0, None)

    def _load(self, db, revision):
        row = db.execute("SELECT body FROM bundles WHERE scope=? AND revision=?",
                         (self.scope, _name(revision))).fetchone()
        if not row:
            raise InputError("unknown_revision")
        return json.loads(row[0])

    def create(self, reference, *, profile="extended", facts=None, checklists=None,
               equivalents=None, effective_at=None, expires_at=None):
        """Create an immutable draft. Corrections always get a fresh ID."""
        revision = uuid4().hex
        start = _now() if effective_at is None else _time(effective_at)
        end = None if expires_at is None else _time(expires_at)
        if end and end <= start:
            raise InputError("invalid_validity_window")
        body = dict(reference=reference, profile=profile, facts=[] if facts is None else facts,
                    checklists={} if checklists is None else checklists,
                    equivalents={} if equivalents is None else equivalents,
                    effective_at=start, expires_at=end, build=BUILD)
        _bindings(body)
        with self._db(True) as db:
            db.execute("INSERT INTO bundles VALUES(?,?,?,?)",
                       (self.scope, revision, json.dumps(body), _now()))
        return revision

    def inspect(self, revision):
        with self._db() as db:
            bundle = self._load(db, revision)
            approval = db.execute("SELECT report_id,actor,stamp FROM approvals WHERE scope=? AND revision=?",
                                  (self.scope, revision)).fetchone()
            state = "approved" if approval else "draft"
            if db.execute("SELECT 1 FROM activations WHERE scope=? AND revision=?",
                          (self.scope, revision)).fetchone():
                state = "active" if self._head(db)[1] == revision else "retired"
            return dict(bundle, revision=revision, state=state,
                        approval=dict(approval) if approval else None)

    def compare(self, revision, probes):
        """Run named synthetic probes against both versions. Store only result metadata."""
        if not isinstance(probes, dict) or not probes:
            raise InputError("empty_comparison")
        with self._db() as db:
            seq, previous = self._head(db)
            old = self._load(db, previous) if previous else None
            new = self._load(db, revision)
        if new["build"] != BUILD or (old and old["build"] != BUILD):
            raise InputError("build_mismatch")
        rows = []
        for label, answer in probes.items():
            _name(label)
            names = sorted(set(new["checklists"]) | set(old["checklists"] if old else []))
            for checklist in [None, *names]:
                def outcome(bundle):
                    if not bundle or (checklist and checklist not in bundle["checklists"]):
                        return None
                    return _summary(_evaluate(bundle, answer, checklist))
                before, after = outcome(old), outcome(new)
                rows.append(dict(probe=label, checklist=checklist, before=before,
                                 after=after, changed=before != after))
        report = dict(report_id=uuid4().hex, revision=revision, previous=previous,
                      base_seq=seq, build=BUILD, created=_now(), rows=rows)
        with self._db(True) as db:
            db.execute("INSERT INTO comparisons VALUES(?,?,?,?,?)",
                       (self.scope, report["report_id"], revision, seq, json.dumps(report)))
        return report

    def report(self, report_id):
        with self._db() as db:
            row = db.execute("SELECT report FROM comparisons WHERE scope=? AND report_id=?",
                             (self.scope, report_id)).fetchone()
            if not row:
                raise InputError("unknown_report")
            return json.loads(row[0])

    def approve(self, revision, report_id, *, actor):
        report = self.report(report_id)
        with self._db(True) as db:
            body = self._load(db, revision)
            _bindings(body)
            if report["revision"] != revision or report["build"] != BUILD or body["build"] != BUILD:
                raise InputError("invalid_comparison")
            if self._head(db)[0] != report["base_seq"]:
                raise InputError("stale_comparison")
            if db.execute("SELECT 1 FROM approvals WHERE scope=? AND revision=?",
                          (self.scope, revision)).fetchone():
                raise InputError("already_approved")
            db.execute("INSERT INTO approvals VALUES(?,?,?,?,?)",
                       (self.scope, revision, report_id, _name(actor), _now()))

    @staticmethod
    def _available(body):
        now = _now()
        if body["build"] != BUILD:
            raise InputError("build_mismatch")
        if now < body["effective_at"] or (body["expires_at"] and now >= body["expires_at"]):
            raise InputError("inactive_revision")

    def activate(self, revision, *, expected_seq, actor, rollback=False):
        """Append one activation event under a write lock. Sequence guards against ABA."""
        with self._db(True) as db:
            seq, current = self._head(db)
            if type(expected_seq) is not int or seq != expected_seq:
                raise InputError("stale_activation")
            body = self._load(db, revision)
            self._available(body)
            _bindings(body)
            approval = db.execute("""SELECT c.base_seq FROM approvals a JOIN comparisons c
                USING(scope,report_id) WHERE a.scope=? AND a.revision=?""",
                                  (self.scope, revision)).fetchone()
            if not approval or current == revision:
                raise InputError("not_activatable")
            prior = db.execute("SELECT 1 FROM activations WHERE scope=? AND revision=?",
                               (self.scope, revision)).fetchone()
            if rollback:
                if not prior:
                    raise InputError("never_active")
            elif prior or approval[0] != seq:
                raise InputError("stale_comparison")
            db.execute("INSERT INTO activations VALUES(?,?,?,?,?,?)",
                       (self.scope, seq + 1, revision, _name(actor), _now(),
                        "rollback" if rollback else "activate"))
            return seq + 1

    def history(self):
        with self._db() as db:
            return [dict(row) for row in db.execute(
                "SELECT seq,revision,actor,stamp,action FROM activations WHERE scope=? ORDER BY seq",
                (self.scope,))]

    def check(self, answer, *, draft_revision, checklist=None):
        with self._db() as db:
            seq, revision = self._head(db)
            if not revision:
                raise InputError("no_active_revision")
            body = self._load(db, revision)
            self._available(body)
        # Evaluate outside the transaction, using only the captured snapshot.
        result = _evaluate(body, answer, checklist)
        workspace, policy_id = json.loads(self.scope)
        metadata = dict(check_id=uuid4().hex, workspace=workspace, policy_id=policy_id,
                        policy_revision=revision, bundle_id=revision, activation_sequence=seq,
                        draft_revision=_name(draft_revision), profile=body["profile"],
                        profile_revision=revision, rule_revision=revision, checklist_id=checklist,
                        checklist_revision=revision if checklist else None, language="en",
                        checker_build=body["build"], schema_version=result["schema_version"], stamp=_now())
        with self._db(True) as db:
            db.execute("INSERT INTO decisions VALUES(?,?,?,?,?)",
                       (self.scope, metadata["check_id"], seq, json.dumps(metadata),
                        json.dumps([c["verdict"] for c in result["claims"]])))
        return dict(metadata, result=result)

    def decision(self, check_id):
        with self._db() as db:
            row = db.execute("SELECT metadata,outcomes FROM decisions WHERE scope=? AND check_id=?",
                             (self.scope, check_id)).fetchone()
            if not row:
                raise InputError("unknown_check")
            return dict(json.loads(row[0]), verdicts=json.loads(row[1]))
