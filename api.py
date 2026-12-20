"""Loopback-only development API for ClaimCheck. No default credentials."""

import asyncio
from contextlib import asynccontextmanager, suppress
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import sqlite3
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from policy_rules import InputError
from monitoring import CheckMonitor
from service_store import ServiceStore, limits, purge, MAX_ANSWER

LOG = logging.getLogger("claimcheck.api")
MAX_BYTES = 1_048_576
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,96}$")]
Role = Literal["agent", "reviewer", "editor", "approver", "custodian"]


class Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Principal(Model):
    workspace: Id
    actor: Id
    roles: list[Role] = Field(min_length=1)


class Policy(Model):
    policy_id: Id


class Revision(Policy):
    policy_revision: Id


class Check(Revision):
    answer: str
    draft_revision: Id
    checklist_id: Id | None = None
    profile_revision: Id | None = None
    result_schema: str | None = None


class Fact(Model):
    id: Id
    text: str
    start: int
    end: int


class Draft(Policy):
    reference: str
    profile: Literal["core", "extended"] = "extended"
    facts: list[Fact] = Field(default_factory=list)
    checklists: dict[Id, list[Id]] = Field(default_factory=dict)
    equivalents: dict[str, Id] = Field(default_factory=dict)
    effective_at: str | None = None
    expires_at: str | None = None


class Compare(Revision):
    probes: dict[Id, str]


class Report(Policy):
    report_id: Id


class Approval(Revision):
    report_id: Id


class Activation(Revision):
    expected_seq: int = Field(ge=0)
    rollback: bool = False


class Decision(Policy):
    check_id: Id


class Control(Policy):
    disabled: bool
    expected_epoch: int = Field(ge=0)
    expected_seq: int = Field(ge=0)


class Feedback(Policy):
    finding_id: Id
    label: Literal["correct", "incorrect", "unclear"]
    explanation: Literal["Evidence matches the finding.", "The verdict misses a condition.",
                         "The wrong passage was cited.", "The claim was split incorrectly.",
                         "A required fact was misclassified.", "The policy needs clarification.",
                         "The draft needs more context."]


# Each route accepts one strict body model. Workspace and actor are never body fields.
ROUTES = {
    "operations/status": (Policy, {"approver"}),
    "operations/control": (Control, {"approver"}),
    "checks": (Check, {"agent"}),
    "review/context": (Policy, {"agent"}),
    "review/version": (Policy, {"agent"}),
    "feedback": (Feedback, {"reviewer"}),
    "decisions/feedback": (Decision, {"reviewer"}),
    "decisions/read": (Decision, {"reviewer"}),
    "decisions/delete": (Decision, {"custodian"}),
    "revisions/create": (Draft, {"editor"}),
    "revisions/compare": (Compare, {"editor"}),
    "revisions/report": (Report, {"editor", "approver"}),
    "revisions/approve": (Approval, {"approver"}),
    "revisions/activate": (Activation, {"approver"}),
    "revisions/inspect": (Revision, {"editor", "approver"}),
    "revisions/history": (Policy, {"editor", "approver"}),
}


def _admin(store, action, data, actor):
    if action == "operations/status":
        return store.control_status()
    if action == "operations/control":
        return store.control(data.disabled, data.expected_seq, data.expected_epoch, actor)
    if action in ("review/context", "review/version"):
        return store.context(version_only=action == "review/version")
    if action == "decisions/feedback":
        return {"corrections": store.corrections(data.check_id)}
    if action == "decisions/read":
        return store.read_decision(data.check_id)
    if action == "decisions/delete":
        store.delete_decision(data.check_id)
        return None
    if action == "revisions/create":
        fields = data.model_dump(exclude={"policy_id"})
        limits(fields)
        return {"policy_revision": store.create(**fields)}
    if action == "revisions/history":
        return {"events": store.history()}
    if action == "revisions/report":
        return store.report(data.report_id)
    body = store.inspect(data.policy_revision)
    limits(body)
    if action == "revisions/inspect":
        return body
    if action == "revisions/compare":
        names = set(body["checklists"])
        with store._db() as db:
            _, active = store._head(db)
            if active:
                previous = store._load(db, active)
                limits(previous)
                names.update(previous["checklists"])
        if (len(data.probes) * (1 + len(names)) > 200
                or any(len(text) > MAX_ANSWER for text in data.probes.values())):
            raise InputError("limit_exceeded")
        return store.compare(data.policy_revision, data.probes)
    if action == "revisions/approve":
        store.approve(data.policy_revision, data.report_id, actor=actor)
        return {"state": "approved"}
    if action == "revisions/activate":
        seq = store.activate(data.policy_revision, actor=actor,
                             expected_seq=data.expected_seq, rollback=data.rollback)
        return {"activation_sequence": seq, "policy_revision": data.policy_revision}
    raise InputError("invalid_operation")


def _status(code):
    if code == "manual_review_required":
        return 503
    if code == "stale_control":
        return 409
    if code in ("unknown_revision", "unknown_report", "unknown_check", "unknown_finding", "no_active_revision"):
        return 404
    if code in ("inactive_revision", "stale_revision", "stale_comparison", "stale_activation",
                "already_approved", "not_activatable", "never_active"):
        return 409
    if code in ("unavailable_verifier", "build_mismatch"):
        return 503
    return 413 if code == "limit_exceeded" else 422


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


async def _body(request, model):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise InputError("json_required")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BYTES:
            raise InputError("limit_exceeded")
        raw.extend(chunk)
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    # Reject unpaired surrogate code points before processing or serializing.
    json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return model.model_validate(obj)


def create_app(path, identities, *, timeout=3.0):
    path = Path(path).resolve()
    directory = TypeAdapter(dict[Annotated[str, Field(pattern="^[0-9a-f]{64}$")], Principal]).validate_python(
        identities, strict=True)
    if not directory:
        raise ValueError("Missing API identities")
    ServiceStore(path, "system", "init").initialize_feedback()

    async def sweep():
        while True:
            await asyncio.sleep(3600)
            try:
                await asyncio.to_thread(purge, path)
            except sqlite3.Error:
                LOG.error("retention_sweep_failed")

    @asynccontextmanager
    async def lifespan(app):
        await asyncio.to_thread(purge, path)
        task = asyncio.create_task(sweep())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.monitor = CheckMonitor()

    @app.get("/")
    @app.get("/ui/{asset}")
    async def interface(asset: str = "index.html"):
        if asset not in ("index.html", "review.css", "review.js"):
            return Response(status_code=404)
        return FileResponse(Path(__file__).parent / "ui" / asset, headers={
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @app.post("/v1/{action:path}")
    async def dispatch(action: str, request: Request):
        request_id = uuid4().hex
        headers = {"Cache-Control": "no-store", "X-Request-ID": request_id}

        def fail(status, code):
            if action == "checks":
                app.state.monitor.record(status)
            if status == 401:
                headers["WWW-Authenticate"] = "Bearer"
            LOG.info("request=%s status=%s code=%s", request_id, status, code)
            return JSONResponse({"code": code, "request_id": request_id}, status, headers)

        auth = request.headers.getlist("authorization")
        scheme, _, token = auth[0].partition(" ") if len(auth) == 1 else ("", "", "")
        principal = directory.get(sha256(token.encode()).hexdigest()) if token else None
        if scheme.lower() != "bearer" or not principal:
            return fail(401, "unauthorized")
        parts = action.split("/")
        check_id = None
        if len(parts) == 3 and parts[0] == "checks" and parts[2] == "feedback":
            check_id = parts[1]
            action = "feedback"
        elif action == "feedback":
            return fail(404, "not_found")
        if action not in ROUTES:
            return fail(404, "not_found")
        model, roles = ROUTES[action]
        if roles.isdisjoint(principal.roles):
            return fail(403, "forbidden")
        if request.url.query:
            return fail(400, "invalid_request")
        try:
            try:
                data = await _body(request, model)
            except ValidationError:
                return fail(422, "invalid_fields")
            except InputError:
                raise
            except (ValueError, RecursionError):
                return fail(400, "invalid_json")
            if action == "checks":
                deadline = monotonic() + timeout
                async with asyncio.timeout(timeout):
                    store = await asyncio.to_thread(ServiceStore, path, principal.workspace, data.policy_id)
                    metadata, result = await asyncio.to_thread(store.prepare, data)
                    response = JSONResponse(dict(metadata, result=result), headers=headers)
                    await asyncio.to_thread(store.save, metadata, result, deadline)
                    app.state.monitor.record(200)
                    return response
            store = await asyncio.to_thread(ServiceStore, path, principal.workspace, data.policy_id)
            if action == "feedback":
                saved = await asyncio.to_thread(store.feedback, check_id, data.finding_id,
                                                principal.actor, data.label, data.explanation)
                return JSONResponse(saved, 201, headers)
            output = await asyncio.to_thread(_admin, store, action, data, principal.actor)
            if output is None:
                return Response(status_code=204, headers=headers)
            return JSONResponse(output, 201 if action == "revisions/create" else 200, headers)
        except InputError as exc:
            code = str(exc)
            return fail(_status(code), code)
        except TimeoutError:
            return fail(504, "deadline_exceeded")
        except sqlite3.OperationalError:
            return fail(503, "storage_unavailable")
        except Exception:
            return fail(500, "processing_failed")

    return app


def configured_app():
    try:
        return create_app(os.environ["CLAIMCHECK_DB"], json.loads(os.environ["CLAIMCHECK_IDENTITIES"],
                                                                 object_pairs_hook=_unique))
    except (KeyError, ValueError, sqlite3.Error):
        raise RuntimeError("Invalid or missing ClaimCheck service configuration") from None


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(configured_app(), host="127.0.0.1", port=8765, access_log=False, ws="none")
