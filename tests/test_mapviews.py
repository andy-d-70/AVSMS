"""Saved views of the map: three per user, with a name (python -m unittest -v)."""
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from switch_overview import auth, config, web

PW = "correct-horse-battery"
VIEW = {"hash": "#/map/hall", "centre": {"id": "one", "hops": 2}, "vlan": 20, "core": True, "routers": False,
        "devices": True, "speed": False, "warn": True, "box": [0, 0, 900, 520]}


class ViewsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ht = Path(tmp.name) / "htpasswd"
        for name in ("boss", "other"):
            auth.set_htpasswd_user(ht, name, PW, rounds=4)
        cfg = config.parse({
            "web": {"allowed_clients": ["192.0.2.0/24"], "secure_cookies": False},
            "database": str(Path(tmp.name) / "v.db"), "auth": {"htpasswd": str(ht), "otp": "off"}, "admins": ["boss"],
            "sites": [{"name": "Hall", "switches": [{"name": "one", "host": "192.0.2.11"}]}]})
        self.app = web.create_app(cfg)
        self.boss = self.login("boss", ("192.0.2.50", 1))
        self.other = self.login("other", ("192.0.2.51", 2))

    def login(self, name, client):
        c = TestClient(self.app, headers={"origin": "http://testserver"}, client=client)
        if name == "boss":                       # the app starts once; the others only sign in
            c.__enter__()
            self.addCleanup(c.__exit__, None, None, None)
        c.post("/api/login", json={"username": name, "password": PW})
        return c

    def test_three_slots_each_with_a_name_and_only_for_the_owner(self):
        self.assertEqual(self.boss.get("/api/map-views").json(), {"views": []})
        r = self.boss.put("/api/map-views/2", json={"name": "  Rack   room ", "view": VIEW})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([(v["slot"], v["name"]) for v in r.json()["views"]], [(2, "Rack room")])
        self.assertEqual(self.boss.get("/api/map-views").json()["views"][0]["view"]["centre"], {"id": "one", "hops": 2})
        self.assertEqual(self.other.get("/api/map-views").json(), {"views": []})            # not shared
        self.boss.put("/api/map-views/2", json={"name": "Renamed", "view": {**VIEW, "vlan": None}})
        self.assertEqual(self.boss.get("/api/map-views").json()["views"][0]["name"], "Renamed")
        self.assertEqual(self.boss.delete("/api/map-views/2").json(), {"views": []})

    def test_only_three_slots_and_only_what_a_view_holds(self):
        self.assertEqual(self.boss.put("/api/map-views/4", json={"name": "x", "view": VIEW}).status_code, 422)
        self.assertEqual(self.boss.put("/api/map-views/0", json={"name": "x", "view": VIEW}).status_code, 422)
        self.assertEqual(self.boss.put("/api/map-views/1", json={"name": "", "view": VIEW}).status_code, 422)
        self.assertEqual(self.boss.put("/api/map-views/1", json={"name": "x" * 41, "view": VIEW}).status_code, 422)
        self.assertEqual(self.boss.put("/api/map-views/1", json={"name": "x", "view": {**VIEW, "hash": "#/users"}}).status_code, 422)
        self.assertEqual(self.boss.put("/api/map-views/1", json={"name": "x", "view": {**VIEW, "extra": 1}}).status_code, 422)
        self.assertEqual(self.boss.put("/api/map-views/1", json={"name": "x", "view": {**VIEW, "box": [1, 2]}}).status_code, 422)

    def test_a_login_is_needed_and_the_origin_is_checked(self):
        anonymous = TestClient(self.app, headers={"origin": "http://testserver"}, client=("192.0.2.52", 3))
        self.assertEqual(anonymous.get("/api/map-views").status_code, 401)
        foreign = TestClient(self.app, headers={"origin": "http://evil.example"}, client=("192.0.2.50", 4))
        foreign.cookies.update(self.boss.cookies)
        self.assertEqual(foreign.put("/api/map-views/1", json={"name": "x", "view": VIEW}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
