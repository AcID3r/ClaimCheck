"""Offline reviewer trial. Requires Python 3.11+ only. All inputs stay in memory."""
import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
from threading import Lock, Timer
from time import monotonic
from uuid import uuid4
import webbrowser

import claimcheck
import revisions
from policy_rules import InputError
from service_store import MAX_ANSWER, MAX_FACTS, MAX_POLICY, _complete

UI = Path(__file__).resolve().parent / "ui"
ASSETS = {"/": ("index.html", "text/html"), "/ui/review.css": ("review.css", "text/css"),
          "/ui/review.js": ("review.js", "text/javascript")}
EXPLANATIONS = {
    "correct": {"Evidence matches the finding."},
    "incorrect": {"The verdict misses a condition.", "The wrong passage was cited.",
                  "The claim was split incorrectly.", "A required fact was misclassified."},
    "unclear": {"The policy needs clarification.", "The draft needs more context."},
}


def passages(text):
    claimcheck._validate(text, "reference")
    if len(text) > MAX_POLICY:
        raise InputError("limit_exceeded")
    if "\x00" in text:
        raise InputError("invalid_reference")
    return list(claimcheck._spans(text))


def selectable(text):
    """Match the checker's first equivalent policy span for duplicate statements."""
    seen = set()
    items = []
    for i, span in enumerate(passages(text)):
        key = claimcheck._key(span["text"])
        if key and key not in seen:
            seen.add(key)
            items.append(dict(span, id=f"statement-{i+1}"))
    return items


def make_policy(text, selected, sequence, *, sample=False, profile="extended"):
    if profile not in ("core", "extended"):
        raise InputError("invalid_profile")
    if not isinstance(selected, list) or not all(isinstance(i, str) for i in selected):
        raise InputError("invalid_checklist")
    if len(selected) > MAX_FACTS or len(selected) != len(set(selected)):
        raise InputError("invalid_checklist")
    choices = {p["id"]: p for p in selectable(text)}
    if not choices or any(i not in choices for i in selected):
        raise InputError("invalid_reference")
    facts = [choices[i] for i in selected]
    equivalents = {}
    lists = {"required": selected} if selected else {}
    if sample:
        facts = [dict(choices["statement-2"], id="receipt")]
        lists = {"returns": ["receipt"]}
        equivalents = {"You need a receipt for returns.": "receipt"}
    body = dict(reference=text, facts=facts, profile=profile, checklists=lists,
                equivalents=equivalents, policy_revision=uuid4().hex, activation_sequence=sequence,
                service_epoch=0)
    revisions._bindings(body)
    return body


class Trial:
    def __init__(self):
        self.lock = Lock()
        self.policies = {"returns": make_policy(claimcheck._RETURNS_POLICY, [], 1, sample=True)}
        self.records = {}
        self.last_seen = monotonic()

    def dispatch(self, route, payload):
        if not isinstance(payload, dict):
            raise InputError("invalid_request")
        key = payload.get("policy_id")
        if route == "/v1/trial/preview":
            return {"statements": selectable(payload.get("reference"))}
        if route == "/v1/trial/policy":
            with self.lock:
                seq = self.policies.get("custom", {}).get("activation_sequence", 0) + 1
                body = make_policy(payload.get("reference"), payload.get("required_ids", []), seq,
                                   profile=payload.get("profile", "extended"))
                self.policies["custom"] = body
            return self.context(body)
        if key not in ("returns", "custom"):
            raise InputError("unknown_revision")
        with self.lock:
            body = self.policies.get(key)
        if not body:
            raise InputError("unknown_revision")
        if route == "/v1/review/context":
            return self.context(body)
        if route == "/v1/review/version":
            return {k: body[k] for k in ("policy_revision", "activation_sequence", "service_epoch")}
        if route == "/v1/checks":
            return self.check(key, body, payload)
        match = re.fullmatch(r"/v1/checks/([0-9a-f]{32})/feedback", route)
        if match:
            return self.feedback(key, match[1], payload)
        raise InputError("unknown_route")

    @staticmethod
    def context(body):
        return {k: v for k, v in body.items() if k != "equivalents"} | {
            "passages": passages(body["reference"])}

    def check(self, key, body, data):
        if data.get("policy_revision") != body["policy_revision"]:
            raise InputError("stale_revision")
        answer = data.get("answer")
        claimcheck._validate(answer, "answer")
        if len(answer) > MAX_ANSWER:
            raise InputError("limit_exceeded")
        draft = data.get("draft_revision")
        if not isinstance(draft, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,96}", draft):
            raise InputError("invalid_draft")
        checklist = data.get("checklist_id")
        result = revisions._evaluate(body, answer, checklist)
        if not _complete(body, answer, checklist, result):
            raise RuntimeError("incomplete")
        check_id = uuid4().hex
        ids = []
        for i, c in enumerate(result["claims"]):
            c["finding_id"] = f"{check_id}-{i}"
            ids.append(c["finding_id"])
        missing = {name: f"{check_id}-m{i}" for i, name in enumerate(result.get("missing_fact_ids", []))}
        revision = body["policy_revision"]
        meta = dict(check_id=check_id, draft_revision=draft, policy_id=key, policy_revision=revision,
                    activation_sequence=body["activation_sequence"], service_epoch=0,
                    profile=body["profile"], profile_revision=revision, rule_revision=revision,
                    checklist_id=checklist, checklist_revision=revision if checklist else None,
                    schema_version=result["schema_version"], checker_build=revisions.BUILD,
                    finding_ids=ids, missing_finding_ids=missing, stamp=datetime.now(timezone.utc).isoformat())
        with self.lock:
            if self.policies.get(key) is not body:
                raise InputError("stale_revision")
            if len(self.records) >= 32:
                del self.records[next(iter(self.records))]
            self.records[check_id] = (meta, [])
        return dict(meta, result=result)

    def feedback(self, key, check_id, data):
        with self.lock:
            if check_id not in self.records:
                raise InputError("unknown_check")
            meta, corrections = self.records[check_id]
            finding = data.get("finding_id")
            if meta["policy_id"] != key or finding not in [
                    *meta["finding_ids"], *meta["missing_finding_ids"].values()]:
                raise InputError("unknown_finding")
            label, reason = data.get("label"), data.get("explanation")
            if not isinstance(label, str) or not isinstance(reason, str) or reason not in EXPLANATIONS.get(label, ()):
                raise InputError("invalid_feedback")
            correction = dict(correction_id=uuid4().hex, check_id=check_id, finding_id=finding,
                              label=label, explanation=reason)
            if len(corrections) >= 64:
                raise InputError("limit_exceeded")
            corrections.append(correction)
            return correction


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.sessions = {}
        self.lock = Lock()

    def session(self, token=None):
        with self.lock:
            now = monotonic()
            self.sessions = {t: s for t, s in self.sessions.items() if now-s.last_seen < 3600}
            if token is None:
                if len(self.sessions) >= 32:
                    del self.sessions[min(self.sessions, key=lambda t: self.sessions[t].last_seen)]
                token = secrets.token_urlsafe(32)
                self.sessions[token] = Trial()
                return token
            if token in self.sessions:
                self.sessions[token].last_seen = now
                return self.sessions[token]
            return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, status, value, content_type="application/json"):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def allowed(self):
        port = self.server.server_port
        host = self.headers.get("Host")
        return (host in (f"127.0.0.1:{port}", f"localhost:{port}") and
                self.headers.get("Origin", "http://" + host) == "http://" + host)

    def do_GET(self):
        if not self.allowed() or self.path not in ASSETS:
            return self.reply(404, {"code": "not_found"})
        file, mime = ASSETS[self.path]
        self.reply(200, (UI/file).read_bytes(), mime)

    def do_POST(self):
        if not self.allowed() or self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return self.reply(403, {"code": "forbidden"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= 1_048_576:
                self.close_connection = True
                return self.reply(413, {"code": "limit_exceeded"})
            raw = self.rfile.read(length)
            if self.path == "/demo-session" and self.headers.get("X-ClaimCheck-Demo") == "1":
                return self.reply(200, {"token": self.server.session(), "custom": True})
            token = self.headers.get("Authorization", "")
            trial = self.server.session(token[7:]) if token.startswith("Bearer ") else None
            if not trial:
                return self.reply(401, {"code": "unauthorized"})
            data = json.loads(raw.decode("utf-8"))
            json.dumps(data, ensure_ascii=False).encode("utf-8")
            result = trial.dispatch(self.path, data)
            self.reply(201 if self.path.endswith("/feedback") else 200, result)
        except InputError as exc:
            self.reply(422, {"code": str(exc)})
        except (ValueError, TypeError, RecursionError):
            self.reply(400, {"code": "invalid_request"})
        except Exception:
            self.reply(500, {"code": "processing_failed"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--open", action="store_true", help="Open the local page in your default browser")
    args = parser.parse_args()
    with Server(args.port) as server:
        address = f"http://127.0.0.1:{server.server_port}/"
        print(f"ClaimCheck is ready at {address}  |  Press Ctrl+C to stop.", flush=True)
        if args.open:
            Timer(.4, webbrowser.open, args=(address,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
