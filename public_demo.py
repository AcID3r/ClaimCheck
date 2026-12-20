"""Anonymous, synthetic-only reviewer demo. Run exactly one ASGI worker."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager, suppress
import json
import secrets
from time import monotonic

from fastapi import FastAPI, Request
from fastapi.responses import Response, JSONResponse
from starlette.concurrency import run_in_threadpool

from review_demo import ASSETS, UI, Trial, InputError, passages

sessions = {}
starts = deque()
traffic = {}
slots = asyncio.Semaphore(3)
TTL = 900


def expire(now):
    for token, trial in list(sessions.items()):
        if now - trial.last_seen >= TTL:
            sessions.pop(token)
            traffic.pop(token, None)


async def sweep():
    while True:
        await asyncio.sleep(30)
        expire(monotonic())


@asynccontextmanager
async def lifetime(app):
    task = asyncio.create_task(sweep())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        sessions.clear()
        traffic.clear()
        starts.clear()


app = FastAPI(lifespan=lifetime, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def privacy(request, call_next):
    response = await call_next(request)
    response.headers.update({
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
    })
    return response


@app.get("/healthz")
async def health():
    return {"ok": True}


@app.get("/{path:path}")
async def asset(path: str):
    if "/" + path not in ASSETS:
        return error(404, "not_found")
    filename, mime = ASSETS["/" + path]
    content = (UI / filename).read_text(encoding="utf-8")
    if not path:
        content = content.replace("<body>", """<body>
        <aside id="hosted" class="wrap"><strong>Public demo · Synthetic examples only.</strong>
        Text is processed on the server. Sessions expire after 15 minutes of inactivity.
        Downloaded reports include excerpts.</aside>""").replace(
            "This check runs on your computer. Use non-sensitive text.",
            "Use synthetic text only. Server limits are 12,000 policy characters, 300 policy statements and 100 draft statements.")
    return Response(content, media_type=mime)


def error(status, code):
    return JSONResponse({"code": code}, status)


def allow(queue, limit, now):
    while queue and queue[0] <= now - 60:
        queue.popleft()
    if len(queue) >= limit:
        return False
    queue.append(now)
    return True


def process(trial, route, raw):
    try:
        data = json.loads(raw.decode("utf-8"))
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        if not isinstance(data, dict):
            return error(400, "invalid_request")
        for field, chars, count in (("reference", 12000, 300), ("answer", 5000, 100)):
            if field in data:
                value = data[field]
                if not isinstance(value, str) or len(value) > chars or len(passages(value)) > count:
                    return error(422, "limit_exceeded")
        if data.get("checklist_id") is not None and data["checklist_id"] not in ("returns", "required"):
            return error(422, "invalid_checklist")
        result = trial.dispatch(route, data)
        return JSONResponse(result, 201 if route.endswith("/feedback") else 200)
    except InputError as exc:
        return error(422, str(exc))
    except (ValueError, TypeError, RecursionError):
        return error(400, "invalid_request")
    except Exception:
        return error(500, "processing_failed")


@app.post("/{path:path}")
async def post(path: str, request: Request):
    now = monotonic()
    expire(now)
    if path == "demo-session":
        if request.headers.get("x-claimcheck-demo") != "1":
            return error(403, "forbidden")
        if len(sessions) >= 64 or not allow(starts, 24, now):
            return error(429, "busy")
        token = secrets.token_urlsafe(32)
        sessions[token] = Trial()
        traffic[token] = deque()
        return {"token": token, "custom": True}
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else ""
    trial = sessions.get(token)
    if trial is None:
        return error(401, "unauthorized")
    if not allow(traffic[token], 90, now) or slots.locked():
        return error(429, "busy")
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        return error(415, "expected_json")
    raw = bytearray()
    try:
        async with asyncio.timeout(8):
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 65536:
                    return error(413, "limit_exceeded")
                raw.extend(chunk)
    except TimeoutError:
        return error(408, "timeout")
    expire(monotonic())
    if token not in sessions:
        return error(401, "unauthorized")
    if path != "v1/review/version":
        trial.last_seen = monotonic()
    async with slots:
        return await run_in_threadpool(process, trial, "/" + path, raw)
