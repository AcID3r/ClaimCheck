import unittest
try:
    import httpx
    import public_demo as demo
except ImportError as exc:
    if exc.name not in ("httpx", "fastapi"):
        raise
    raise unittest.SkipTest("Install requirements-api.txt") from exc


class PublicTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        lifespan = demo.lifetime(demo.app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=demo.app), base_url="https://test")
        self.addAsyncCleanup(self.client.aclose)

    async def start(self):
        response = await self.client.post("/demo-session", headers={"X-ClaimCheck-Demo": "1"})
        return response.json()["token"]

    async def send(self, token, route, **data):
        return await self.client.post("/v1/" + route, headers={"Authorization": "Bearer " + token}, json=data)

    async def test_separate_visitors(self):
        a, b = await self.start(), await self.start()
        self.assertEqual((await self.send(a, "trial/policy", reference="Access costs $28.")).status_code, 200)
        other = await self.send(b, "review/context", policy_id="custom")
        self.assertEqual(other.status_code, 422)
        self.assertNotIn("28", other.text)
        self.assertEqual((await self.send("", "review/context", policy_id="returns")).status_code, 401)

    async def test_polling_does_not_extend_session(self):
        token = await self.start()
        trial = demo.sessions[token]
        before = trial.last_seen
        await self.send(token, "review/version", policy_id="returns")
        self.assertEqual(before, trial.last_seen)
        trial.last_seen -= 901
        self.assertEqual((await self.send(token, "review/context", policy_id="returns")).status_code, 401)
        self.assertNotIn(token, demo.traffic)

    async def test_limits(self):
        token = await self.start()
        for size, code in [(12001, 422), (70000, 413)]:
            self.assertEqual((await self.send(token, "trial/preview", reference="x"*size)).status_code, code)
        demo.traffic[token].extend([demo.monotonic()] * 90)
        self.assertEqual((await self.send(token, "review/context", policy_id="returns")).status_code, 429)
        demo.starts.extend([demo.monotonic()] * 24)
        self.assertEqual((await self.client.post("/demo-session", headers={"X-ClaimCheck-Demo": "1"})).status_code, 429)

    async def test_surface(self):
        home = await self.client.get("/")
        self.assertIn("Synthetic examples only", home.text)
        self.assertNotIn("runs on your computer", home.text)
        self.assertEqual(home.headers["cache-control"], "no-store")
        self.assertEqual((await self.client.get("/healthz")).status_code, 200)
        for route in ("/docs", "/openapi.json", "/documents/release.md", "/api.py"):
            self.assertEqual((await self.client.get(route)).status_code, 404)
        self.assertEqual((await self.client.post("/demo-session")).status_code, 403)
