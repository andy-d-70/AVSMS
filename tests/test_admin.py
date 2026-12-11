"""Users, roles and ordering (no network)."""
import tempfile
import unittest

from fastapi.testclient import TestClient

from switch_overview import demo
from switch_overview.web import create_app

from .test_web import PW, make_cfg

NEW = "another-long-password"


class AdminTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg, _ = make_cfg(tmp.name)
        self.cfg.admins = ("alice",)
        self.app = create_app(self.cfg, poll_fn=demo.poll_switch)
        self.root = self.client()
        self.root.__enter__()
        self.addCleanup(self.root.__exit__, None, None, None)
        self.assertEqual(self.login(self.root, "alice", PW), 200)

    def client(self):
        return TestClient(self.app, base_url="http://testserver", client=("192.0.2.50", 1))

    def login(self, client, user, password):
        return client.post("/api/login", json={"username": user, "password": password}).status_code

    def add(self, name="bob", role="viewer", password=NEW, own=PW, client=None, **extra):
        return (client or self.root).post("/api/users", json={
            "username": name, "role": role, "password": password, "own_password": own, **extra}).status_code

    def test_add_login_roles_delete(self):
        self.assertEqual(self.add(password="short"), 422)
        self.assertEqual(self.add(name="bad name"), 422)
        self.assertEqual(self.add(name="Alice"), 409)                     # shadows htpasswd
        self.assertEqual(self.add(source="ldap"), 422)                    # no directory
        self.assertEqual(self.add(), 200)
        self.assertEqual(self.add(name="BOB"), 409)
        bob = self.client()
        self.assertEqual(self.login(bob, "bob", "wrong-password-1"), 401)
        self.assertEqual(self.login(bob, "bob", NEW), 200)
        me = bob.get("/api/me").json()
        self.assertEqual((me["admin"], me["can_change_password"], me["can_edit_colors"]), (False, True, False))
        self.assertEqual(bob.get("/api/sites").status_code, 200)
        for call in (bob.get("/api/users"), bob.delete("/api/order"),
                     bob.post("/api/order", json={"sites": [], "switches": []})):
            self.assertEqual(call.status_code, 403)
        self.assertEqual(self.add(name="eve", own=NEW, client=bob), 403)

        change = {"role": "admin", "own_password": PW}
        self.assertEqual(self.root.post("/api/users/local/bob", json=change).status_code, 200)
        self.assertTrue(bob.get("/api/me").json()["admin"])               # at once
        self.root.post("/api/users/local/bob", json={**change, "password": "reset-password-9"})
        self.assertEqual(bob.get("/api/me").status_code, 401)             # logged out by reset
        self.assertEqual(self.login(bob, "bob", "reset-password-9"), 200)
        self.root.post("/api/users/local/bob/delete", json={"own_password": PW})
        self.assertEqual(bob.get("/api/me").status_code, 401)
        self.assertEqual(self.login(bob, "bob", "reset-password-9"), 401)

    def test_protections(self):
        own = {"own_password": PW}
        self.assertEqual(self.root.post("/api/users/htpasswd/alice", json={"role": "viewer", **own}).status_code, 422)
        self.assertEqual(self.root.post("/api/users/htpasswd/alice/delete", json=own).status_code, 422)
        self.assertEqual(self.root.post("/api/users/local/nobody/delete", json=own).status_code, 404)
        self.assertEqual(self.root.post("/api/users", json={"username": "x", "password": NEW, **own},
                                        headers={"Origin": "https://evil.example"}).status_code, 403)
        listing = self.root.get("/api/users").json()["users"]
        self.assertEqual([(u["username"], u["from_config"], u["me"]) for u in listing], [("alice", True, True)])
        self.assertNotIn("$2", str(listing))
        for _ in range(5):                       # confirming with a password is rate limited
            self.root.post("/api/freeze", json={"frozen": True, "secret": "wrong"})
        self.assertEqual(self.root.post("/api/freeze", json={"frozen": True, "secret": PW}).status_code, 429)

    def test_own_password(self):
        self.add()
        first, second = self.client(), self.client()
        self.assertEqual((self.login(first, "bob", NEW), self.login(second, "bob", NEW)), (200, 200))
        r = first.post("/api/me/password", json={"own_password": NEW, "password": "brand-new-password"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual((first.get("/api/me").status_code, second.get("/api/me").status_code), (200, 401))
        self.assertEqual(self.login(second, "bob", "brand-new-password"), 200)
        r = self.root.post("/api/me/password", json={"own_password": PW, "password": "brand-new-password"})
        self.assertEqual(r.status_code, 422)                              # htpasswd user

    def test_order(self):
        def order():
            sites = self.root.get("/api/sites").json()["sites"]
            return [s["id"] for s in sites[0]["switches"]]

        self.assertEqual(order(), ["sw-1", "sw-2"])
        r = self.root.post("/api/order", json={"sites": ["site-a", "gone"], "switches": ["sw-2", "sw-1"]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(order(), ["sw-2", "sw-1"])
        self.root.delete("/api/order")
        self.assertEqual(order(), ["sw-1", "sw-2"])


if __name__ == "__main__":
    unittest.main()
