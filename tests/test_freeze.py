"""The configuration freeze, and no password for administrators' changes (python -m unittest -v)."""
import unittest

from switch_overview import freeze

from .test_routers import PW, Base


class FreezeTest(Base):
    def set(self, client, frozen, secret=PW):
        return client.post("/api/freeze", json={"frozen": frozen, "secret": secret})

    def test_changes_need_no_password(self):
        r = self.client().post("/api/users", json={"username": "new", "source": "local", "role": "viewer",
                                                   "password": "another-long-password", "sites": []})
        self.assertEqual(r.status_code, 200, r.text)

    def test_arming_asks_for_the_password(self):
        boss = self.client()
        self.assertEqual(self.set(self.client("viewer"), True).status_code, 403)
        self.assertEqual(self.set(boss, True, "wrong").status_code, 403)
        self.assertIsNone(boss.get("/api/me").json()["frozen"])
        self.assertEqual(self.set(boss, True).status_code, 200)
        self.assertEqual(boss.get("/api/me").json()["frozen"]["by"], "alice")

    def test_frozen_refuses_changes_but_not_looking(self):
        boss = self.client()
        self.set(boss, True)
        self.assertEqual(boss.post("/api/sites", json={"name": "Annex"}).status_code, 423)
        self.assertEqual(boss.post("/api/switches/sw-1/enabled", json={"enabled": False}).status_code, 423)
        self.assertEqual(boss.get("/api/sites").status_code, 200)
        self.assertEqual(boss.post("/api/health/ack-all", json={}).status_code, 200)
        self.assertEqual(boss.post("/api/layout", json={"positions": {}, "view": [0, 0, 1, 1]}).status_code, 200)
        self.assertEqual(self.set(boss, False, "wrong").status_code, 403)
        self.assertEqual(self.set(boss, False).status_code, 200)
        self.assertEqual(boss.post("/api/sites", json={"name": "Annex"}).status_code, 200)

    def test_every_writing_route_passes_the_check(self):
        """The check hangs on same_origin: a writing route without it would ignore the freeze."""
        for route in self.app.routes:
            writes = {m for m in (getattr(route, "methods", None) or ()) if m in ("POST", "PUT", "DELETE")}
            if writes:
                names = [d.call.__name__ for d in route.dependant.dependencies]
                self.assertIn("same_origin", names, route.path)

    def test_allowed_list_names_real_routes(self):
        writing = {(m, r.path) for r in self.app.routes for m in (getattr(r, "methods", None) or ())}
        self.assertEqual(freeze.ALLOWED - writing, set())


if __name__ == "__main__":
    unittest.main()
