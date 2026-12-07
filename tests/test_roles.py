"""Roles per site, and disabled switches (no network)."""
import asyncio
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from switch_overview import auth, config, demo
from switch_overview.poller import Poller
from switch_overview.store import Store
from switch_overview.web import create_app

from .test_web import PW


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        htp = os.path.join(tmp.name, "htpasswd")
        for name in ("boss", "andy"):
            auth.set_htpasswd_user(htp, name, PW, rounds=4)
        self.cfg = config.parse({
            "demo": True, "database": os.path.join(tmp.name, "t.db"), "admins": ["boss"],
            "web": {"secure_cookies": False, "allowed_clients": ["192.0.2.0/24"]}, "auth": {"htpasswd": htp},
            "discovery": {"networks": ["203.0.113.0/24"]},
            "sites": [{"name": "Hall", "switches": [{"name": "One", "host": "192.0.2.1"}]},
                      {"name": "Foobar", "switches": [{"name": "Two", "host": "192.0.2.2"}]}]})
        self.polls = []

        async def poll(sw):
            self.polls.append(sw.id)
            return await demo.poll_switch(sw)

        app = create_app(self.cfg, poll_fn=poll)
        self.boss, self.andy = (TestClient(app, base_url="http://testserver", client=("192.0.2.50", 1))
                                for _ in range(2))
        self.boss.__enter__()
        self.addCleanup(self.boss.__exit__, None, None, None)
        for client, name in ((self.boss, "boss"), (self.andy, "andy")):
            self.assertEqual(client.post("/api/login", json={"username": name, "password": PW}).status_code, 200)

    def role(self, name, rights, sites, user="andy"):
        self.assertEqual(self.boss.post("/api/roles", json={"name": name, "rights": rights, "own_password": PW}).status_code, 200)
        r = self.boss.post("/api/grants", json={"kind": "user", "source": "htpasswd", "name": user, "role": name,
                                                "sites": sites, "own_password": PW})
        self.assertEqual(r.status_code, 200, r.text)

    def view_both(self):
        r = self.boss.post("/api/users/htpasswd/andy",
                           json={"role": "viewer", "own_password": PW, "sites": ["hall", "foobar"]})
        self.assertEqual(r.status_code, 200)


class RoleTest(Base):
    def test_viewer_only_looks(self):
        self.view_both()
        sites = self.andy.get("/api/sites").json()["sites"]
        self.assertEqual([s["can"] for s in sites], [[], []])
        for url, body in (("/api/switches/one/enabled", {"enabled": False}),
                          ("/api/vlan-colors", {"colors": {"10": "#000000"}, "site": "hall"}),
                          ("/api/switches/one/ports/1/discover", None),
                          ("/api/switches/one/move", {"site": "existing", "site_id": "foobar"}),
                          ("/api/roles", {"name": "x", "rights": []})):
            self.assertEqual(self.andy.post(url, json=body).status_code, 403, url)
        self.assertEqual(self.andy.get("/api/roles").status_code, 403)

    def test_right_holds_on_its_site_only(self):
        self.view_both()
        self.role("Finder", ["discover"], ["foobar"])
        self.assertTrue(self.andy.get("/api/me").json()["can_discover"])
        self.assertEqual({s["id"]: s["can"] for s in self.andy.get("/api/sites").json()["sites"]},
                         {"hall": [], "foobar": ["discover"]})
        self.assertEqual(self.andy.post("/api/sites/foobar", json={"name": "Foo"}).status_code, 200)
        self.assertEqual(self.andy.post("/api/sites/hall", json={"name": "x"}).status_code, 404)
        move = lambda sid, to: self.andy.post(f"/api/switches/{sid}/move", json={"site": "existing", "site_id": to})
        self.assertEqual(move("one", "foobar").status_code, 404)       # not from a view-only site
        self.assertEqual(move("two", "hall").status_code, 422)         # and not into one
        self.assertEqual(self.andy.post("/api/switches/two/enabled", json={"enabled": False}).status_code, 403)
        self.assertEqual(len(self.andy.get("/api/sites").json()["sites"]), 2)      # still sees both

    def test_assignment_grants_sight_and_ends_with_the_role(self):
        self.role("Colours", ["colors"], ["foobar"])
        self.assertEqual([s["id"] for s in self.andy.get("/api/sites").json()["sites"]], ["foobar"])
        body = {"colors": {"10": "#000000"}, "site": "foobar"}
        self.assertEqual(self.andy.post("/api/vlan-colors", json=body).status_code, 200)
        self.assertEqual(self.andy.post("/api/vlan-colors", json={**body, "site": "hall"}).status_code, 404)
        self.assertEqual(self.andy.post("/api/vlan-colors", json={**body, "site": ""}).status_code, 403)
        listed = self.boss.get("/api/roles").json()
        self.assertEqual((listed["roles"], listed["grants"][0]["sites"]),
                         ([{"name": "Colours", "rights": ["colors"]}], ["foobar"]))
        self.assertEqual(self.boss.post("/api/roles/delete", json={"name": "Colours", "own_password": PW}).status_code, 200)
        self.assertEqual(self.andy.get("/api/sites").json()["sites"], [])
        self.assertEqual(self.andy.post("/api/vlan-colors", json=body).status_code, 403)

    def test_changes_need_the_own_password(self):
        self.assertEqual(self.boss.post("/api/roles", json={"name": "R", "own_password": "wrong"}).status_code, 403)
        self.assertEqual(self.boss.post("/api/roles", json={"name": "R"}).status_code, 403)
        bad = {"kind": "group", "source": "htpasswd", "name": "g", "role": "R", "sites": ["hall"], "own_password": PW}
        self.boss.post("/api/roles", json={"name": "R", "own_password": PW})
        self.assertEqual(self.boss.post("/api/grants", json=bad).status_code, 422)


class DisableTest(Base):
    def test_disabled_switch(self):
        self.boss.get("/api/switches/one")
        self.boss.get("/api/switches/two")
        self.role("Operator", ["switches"], ["hall"])
        url = "/api/switches/one/enabled"
        self.assertEqual(self.andy.post(url, json={"enabled": False},
                                        headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.andy.post("/api/switches/two/enabled", json={"enabled": False}).status_code, 404)
        since = self.andy.post(url, json={"enabled": False}).json()["disabled"]
        self.assertTrue(since)
        sites = {s["id"]: s for s in self.boss.get("/api/sites").json()["sites"]}
        self.assertEqual((sites["hall"]["switches"][0]["disabled"], sites["foobar"]["switches"][0]["disabled"]),
                         (since, None))
        shown = self.boss.get("/api/switches/one").json()
        self.assertEqual((shown["disabled"], shown["refreshing"], bool(shown["data"])), (since, False, True))
        self.assertEqual(self.boss.post("/api/switches/one/ports/1/discover").status_code, 409)
        node = next(n for n in self.boss.get("/api/topology").json()["nodes"] if n["id"] == "one")
        self.assertEqual(node["state"], "disabled")
        self.assertNotIn("hall", [k for v in self.boss.get("/api/vlans").json()["vlans"] for k in v["sites"]])
        trace = self.boss.get("/api/vlans/1").json()
        states = {sw["id"]: (sw["state"], sw["ports"]) for site in trace["sites"] for sw in site["switches"]}
        self.assertEqual(states["one"], ("disabled", []))
        items = [i for i in self.boss.get("/api/devices").json()["items"] if i["switch"] == "one"]
        self.assertEqual([i["port"] for i in items], [None])             # the switch itself only
        self.assertIsNone(self.andy.post(url, json={"enabled": True}).json()["disabled"])
        self.assertIsNone(self.boss.get("/api/switches/one").json()["disabled"])

    def test_no_polls_while_disabled(self):
        async def main():
            store = Store(self.cfg.database)
            store.disabled_set("one", 1.0)
            polled = []

            async def poll(sw):
                polled.append(sw.id)
                return await demo.poll_switch(sw)

            poller = Poller(self.cfg, store, poll)
            await poller.start()                               # reads who is disabled
            sw = self.cfg.switch("one")
            self.assertFalse(await poller.poll(sw))
            await poller.view("one")
            await poller.refresh("one")
            self.assertEqual(polled, [])
            poller.enable("one")
            self.assertTrue(await poller.poll(sw))
            self.assertEqual(polled, ["one"])
            await poller.stop()
            store.close()

        self.cfg.disabled.clear()
        asyncio.run(main())


if __name__ == "__main__":
    unittest.main()
