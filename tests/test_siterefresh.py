"""Refresh site: reads the switches of the site and its subsites, once a minute per site, for anyone who sees the site.
One event loop for the whole test: the job runs on after the request that started it (the test client would cancel it)."""
import asyncio
import os
import tempfile
import unittest

import httpx

from switch_overview import auth, config, demo, siterefresh
from switch_overview.web import create_app

PW = "correct horse battery"


class RefreshTest(unittest.TestCase):
    def run_app(self, check):
        async def main():
            with tempfile.TemporaryDirectory() as tmp:
                htp = os.path.join(tmp, "htpasswd")
                auth.set_htpasswd_user(htp, "alice", PW, rounds=4)
                polled = []

                async def poll_fn(sw):
                    polled.append(sw.id)
                    await asyncio.sleep(0.6)
                    return await demo.poll_switch(sw)

                cfg = config.parse({
                    "demo": True, "database": os.path.join(tmp, "t.db"), "admins": ["alice"],
                    "web": {"secure_cookies": False, "allowed_clients": ["192.0.2.0/24"]},
                    "auth": {"htpasswd": htp, "otp": "off"},
                    "sites": [{"name": "Hall", "switches": [{"name": "H1", "host": "192.0.2.1"}, {"name": "H2", "host": "192.0.2.2"}]},
                              {"name": "Yard", "switches": [{"name": "Y1", "host": "192.0.2.3"}]}]})
                app = create_app(cfg, poll_fn=poll_fn)
                async with app.router.lifespan_context(app):
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("192.0.2.10", 5)),
                                                 base_url="http://testserver") as client:
                        self.assertEqual((await client.post("/api/login", json={"username": "alice", "password": PW})).status_code, 200)
                        await check(client, polled, cfg)
        asyncio.run(main())

    def test_reads_the_switches_of_the_site_once_a_minute(self):
        async def check(client, polled, cfg):
            ids = {s["name"]: s["id"] for s in (await client.get("/api/sites")).json()["sites"]}
            hall, yard = ids["Hall"], ids["Yard"]
            cfg.sites[1].parent = hall                       # Yard is a subsite of Hall: refreshing Hall reads it too
            polled.clear()
            first = (await client.post(f"/api/site-refresh/{hall}")).json()
            self.assertEqual((first["started"], first["switches"]), (True, 3))
            self.assertEqual(sorted((await client.get("/api/site-refresh")).json()["sites"]), sorted([hall, yard]))   # both show the sign
            mid = (await client.get("/api/site-refresh")).json()["switches"]
            self.assertTrue(mid and set(mid) <= {"h1", "h2", "y1"})                                  # each switch shows its own sign
            self.assertTrue((await client.post(f"/api/site-refresh/{hall}")).json()["running"])      # a second click: already on it
            for _ in range(100):
                if not (await client.get("/api/site-refresh")).json()["sites"]:
                    break
                await asyncio.sleep(0.1)
            self.assertEqual((await client.get("/api/site-refresh")).json(), {"sites": [], "switches": []})
            self.assertEqual(sorted(polled), ["h1", "h2", "y1"])
            again = (await client.post(f"/api/site-refresh/{hall}")).json()
            self.assertEqual(again["started"], False)
            self.assertTrue(0 < again["wait"] <= siterefresh.COOLDOWN_S)
            cfg.sites[1].parent = ""
            self.assertTrue((await client.post(f"/api/site-refresh/{yard}")).json()["started"])       # asked for by itself: not held back
        self.run_app(check)

    def test_unknown_site_and_foreign_origin(self):
        async def check(client, polled, cfg):
            self.assertEqual((await client.post("/api/site-refresh/nowhere")).status_code, 404)
            self.assertEqual((await client.post("/api/site-refresh/x", headers={"Origin": "https://evil.example"})).status_code, 403)
        self.run_app(check)


if __name__ == "__main__":
    unittest.main()
