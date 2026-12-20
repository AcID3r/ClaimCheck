"""Run one synthetic policy through a temporary loopback server."""

from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import socket
from tempfile import TemporaryDirectory
import threading
import time

import uvicorn

from api import create_app


class LocalServer:
    """Exercise the actual ASGI application on a temporary loopback port."""

    def __init__(self, app):
        self.socket = socket.socket()
        self.socket.bind(("127.0.0.1", 0))
        self.connection = HTTPConnection(*self.socket.getsockname(), timeout=5)
        self.server = uvicorn.Server(uvicorn.Config(app, ws="none", log_config=None,
                                                   access_log=False, lifespan="on"))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.socket]},
                                       daemon=True)

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 5
        while not self.server.started:
            if not self.thread.is_alive() or time.monotonic() > deadline:
                self.__exit__()
                raise RuntimeError("Loopback test server failed to start")
            time.sleep(.01)
        return self

    def __exit__(self, *args):
        self.connection.close()
        self.server.should_exit = True
        self.thread.join(5)
        self.socket.close()

    def post(self, path, *, headers, content=b""):
        self.connection.request("POST", path, body=content, headers=headers)
        response = self.connection.getresponse()
        return response.status, response.headers, response.read()


def main():
    roles = ("agent", "reviewer", "editor", "approver", "custodian")
    tokens = {role: secrets.token_urlsafe(32) for role in roles}
    identities = {sha256(token.encode()).hexdigest(): dict(
        workspace="demo", actor=role + "-demo", roles=[role]) for role, token in tokens.items()}
    with TemporaryDirectory() as temp, LocalServer(
            create_app(Path(temp) / "demo.sqlite3", identities)) as server:

        def send(role, route, **fields):
            headers = {"Authorization": "Bearer " + tokens[role], "Content-Type": "application/json"}
            code, _, body = server.post("/v1/" + route, headers=headers,
                                        content=json.dumps(dict(policy_id="returns", **fields)).encode())
            if code >= 400:
                raise RuntimeError(json.loads(body)["code"])
            print(role, route, code)
            return json.loads(body) if body else None

        reference = "Shipping costs $5. A receipt is required for returns."
        draft = "Shipping costs $5. We offer free pickup."
        revision = send("editor", "revisions/create", reference=reference,
                        facts=[dict(id="receipt", text=reference[19:], start=19, end=len(reference))],
                        checklists={"returns": ["receipt"]})
        report = send("editor", "revisions/compare", **revision, probes={"example": draft})
        send("approver", "revisions/report", report_id=report["report_id"])
        send("approver", "revisions/approve", **revision, report_id=report["report_id"])
        send("approver", "revisions/activate", **revision, expected_seq=report["base_seq"])
        check = send("agent", "checks", **revision, answer=draft, draft_revision="d1",
                     checklist_id="returns", result_schema="2.0")
        print(json.dumps(check["result"], indent=2))
        send("reviewer", "decisions/read", check_id=check["check_id"])
        send("custodian", "decisions/delete", check_id=check["check_id"])


if __name__ == "__main__":
    main()
