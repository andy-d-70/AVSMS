"""Measure one switch: administrators only, one at a time, reads only."""
import asyncio
import os
import tempfile
import unittest

import httpx

from switch_overview import auth, config, demo, snmp
from switch_overview.web import create_app

PW = "correct horse battery"


class MeasureTest(unittest.TestCase):
    def run_app(self, check):
        async def main():
            with tempfile.TemporaryDirectory() as tmp:
                htp = os.path.join(tmp, "htpasswd")
                for name in ("alice", "viewer"):
                    auth.set_htpasswd_user(htp, name, PW, rounds=4)
                cfg = config.parse({
                    "demo": True, "database": os.path.join(tmp, "t.db"), "admins": ["alice"],
                    "web": {"secure_cookies": False, "allowed_clients": ["192.0.2.0/24"]},
                    "auth": {"htpasswd": htp, "otp": "off"},
                    "sites": [{"name": "Hall", "switches": [{"name": "H1", "host": "192.0.2.1"}]}]})
                app = create_app(cfg, poll_fn=demo.poll_switch)
                async with app.router.lifespan_context(app):
                    def client():
                        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("192.0.2.10", 5)), base_url="http://testserver")
                    async with client() as admin, client() as viewer:
                        for c, name in ((admin, "alice"), (viewer, "viewer")):
                            self.assertEqual((await c.post("/api/login", json={"username": name, "password": PW})).status_code, 200)
                        await check(admin, viewer)
        asyncio.run(main())

    def test_administrators_get_the_times_of_each_table(self):
        async def check(admin, viewer):
            self.assertEqual((await viewer.post("/api/status/measure", json={"switch_id": "h1"})).status_code, 403)
            self.assertEqual((await admin.post("/api/status/measure", json={"switch_id": "nowhere"})).status_code, 404)
            self.assertEqual((await admin.post("/api/status/measure", json={"switch_id": "h1", "more": 1})).status_code, 422)
            self.assertEqual((await admin.post("/api/status/measure", json={"switch_id": "h1"}, headers={"Origin": "https://evil.example"})).status_code, 403)
            got = (await admin.post("/api/status/measure", json={"switch_id": "h1"})).json()
            self.assertEqual(set(got), {"request_ms", "total_ms", "tables"})
            self.assertEqual(set(got["tables"][0]), {"table", "ms", "rows", "requests", "error"})
        self.run_app(check)

    def test_a_second_measurement_is_refused_while_one_runs(self):
        async def check(admin, viewer):
            both = await asyncio.gather(*[admin.post("/api/status/measure", json={"switch_id": "h1"}) for _ in range(2)])
            self.assertEqual(sorted(r.status_code for r in both), [200, 409])
        self.run_app(check)


class FunctionTest(unittest.TestCase):
    def test_every_table_is_timed_and_a_failing_one_is_noted(self):
        class Fake:
            def __init__(self, sw):
                self.requests = 0

            async def open(self):
                pass

            async def get(self, oids):
                return {}

            async def _walk(self, column, limit):
                self.requests += 2
                if column == snmp.IF_NAME:
                    raise ConnectionError("no SNMP response")
                return {"1": 1, "2": 2}

        real, snmp.Session = snmp.Session, Fake
        try:
            got = asyncio.run(snmp.measure(None))
        finally:
            snmp.Session = real
        self.assertEqual(len(got["tables"]), len(snmp.COLUMNS))
        first = got["tables"][0]
        self.assertEqual((first["rows"], first["requests"], first["error"]), (2, 2, ""))
        broken = next(t for t in got["tables"] if t["table"] == snmp.TABLE_NAMES[snmp.IF_NAME])
        self.assertEqual((broken["rows"], broken["requests"]), (0, 2))
        self.assertIn("no SNMP response", broken["error"])
        self.assertGreaterEqual(got["request_ms"], 0)


if __name__ == "__main__":
    unittest.main()
