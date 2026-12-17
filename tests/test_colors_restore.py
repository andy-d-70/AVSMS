"""A VLAN colour changed by hand can go back to the imported one (python -m unittest -v)."""
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from switch_overview import auth, config, store, web


class ColorsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ht = Path(tmp.name) / "htpasswd"
        auth.set_htpasswd_user(ht, "boss", "correct-horse-battery", rounds=4)
        cfg = config.parse({
            "web": {"allowed_clients": ["192.0.2.0/24"], "secure_cookies": False},
            "database": str(Path(tmp.name) / "c.db"), "auth": {"htpasswd": str(ht), "otp": "off"}, "admins": ["boss"],
            "sites": [{"name": "Hall", "switches": [{"name": "one", "host": "192.0.2.11"}]}]})
        self.client = TestClient(web.create_app(cfg), headers={"origin": "http://testserver"}, client=("192.0.2.50", 1))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.client.post("/api/login", json={"username": "boss", "password": "correct-horse-battery"})

    def colors(self):
        return self.client.get("/api/vlans").json()

    def test_by_hand_over_an_import_and_back(self):
        self.assertEqual(self.client.post("/api/vlan-colors", json={"colors": {"20": "#112233"}}).status_code, 200)     # the import
        self.assertEqual(self.colors()["vlan_imported"], {})
        self.client.post("/api/vlan-colors", json={"colors": {"20": "#445566"}, "manual": True})                     # by hand
        data = self.colors()
        self.assertEqual(data["vlan_colors"]["20"], "#445566")
        self.assertEqual(data["vlan_imported"], {"20": "#112233"})
        self.assertEqual(self.client.post("/api/vlan-colors/restore?vlan=20").status_code, 200)
        data = self.colors()
        self.assertEqual(data["vlan_colors"]["20"], "#112233")
        self.assertEqual(data["vlan_imported"], {})

    def test_a_colour_that_was_never_imported_has_nothing_to_go_back_to(self):
        self.client.post("/api/vlan-colors", json={"colors": {"30": "#445566"}, "manual": True})
        self.assertEqual(self.colors()["vlan_imported"], {})
        self.assertEqual(self.client.post("/api/vlan-colors/restore?vlan=30").status_code, 404)

    def test_default_removes_both(self):
        self.client.post("/api/vlan-colors", json={"colors": {"20": "#112233"}})
        self.client.post("/api/vlan-colors", json={"colors": {"20": "#445566"}, "manual": True})
        self.client.delete("/api/vlan-colors?vlan=20")
        self.assertNotIn("20", self.colors()["vlan_colors"])
        self.assertEqual(self.client.post("/api/vlan-colors/restore?vlan=20").status_code, 404)

    def test_an_old_database_takes_what_it_has_as_imported(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp, "old.db"))
            db = sqlite3.connect(path)          # the table as it was before the column existed
            db.execute("CREATE TABLE vlan_colors (vlan INTEGER PRIMARY KEY, color TEXT NOT NULL, type TEXT NOT NULL DEFAULT '')")
            db.execute("INSERT INTO vlan_colors VALUES (7, '#abcdef', '')")
            db.commit()
            db.close()
            again = store.Store(path)
            self.addCleanup(again.close)
            self.assertEqual(again.colors_get()[7][0], "#abcdef")
            again.colors_set({7: "#000001"}, manual=True)
            self.assertEqual(again.colors_changed(), {7: "#abcdef"})


if __name__ == "__main__":
    unittest.main()
