"""Device comments, per-user features and the devices of the inventory (python -m unittest -v)."""
import time
import unittest
from unittest import mock

from switch_overview import clients

from .test_routers import Base

MAC, OTHER = "001122334455", "001122334466"


def device(mac, **more):
    return {"mac": mac, "switch": "sw-1", "switch_name": "sw-1", "site": "Hall", "port": 3, "name": mac, "ips": [],
            "vendor": "Alpha", "dns": "", "lldp": "", "vlan": 10, "seen": time.time(), "uplink": False, **more}


class CommentTest(Base):
    def setUp(self):
        super().setUp()
        self.found = [device(MAC), device(OTHER)]
        patch = mock.patch.object(clients, "items_for_all", side_effect=lambda *a: list(self.found))
        patch.start()
        self.addCleanup(patch.stop)
        self.boss = self.client()
        self.assertEqual(self.boss.post("/api/users", json={"username": "uma", "source": "local", "role": "viewer",
                                        "password": "correct-horse-battery", "sites": ["hall"]}).status_code, 200)
        self.assertEqual(self.boss.post("/api/users", json={"username": "ben", "source": "local", "role": "viewer",
                                        "password": "correct-horse-battery", "sites": ["hall"]}).status_code, 200)

    def allow(self, name, *features, source="local"):
        r = self.boss.post(f"/api/security/features/{source}/{name}", json={"features": list(features)})
        self.assertEqual(r.status_code, 200, r.text)

    def say(self, client, text, *macs):
        return client.post("/api/device-comments", json={"macs": list(macs or [MAC]), "text": text})

    def row(self, client, mac=MAC):
        return next(d for d in client.get("/api/inventory/devices").json()["devices"] if d["mac"] == mac)

    def test_features_are_off_until_switched_on(self):
        uma = self.client("uma")
        for path in ("/api/inventory", "/api/inventory/devices", "/api/vendors"):
            self.assertEqual(uma.get(path).status_code, 403, path)
        self.assertEqual(self.say(uma, "x").status_code, 403)
        self.assertEqual(uma.post("/api/security/features/local/uma", json={"features": ["inventory"]}).status_code, 403)
        self.allow("uma", "inventory")
        self.assertEqual(uma.get("/api/inventory").status_code, 200)
        self.assertEqual(uma.get("/api/vendors").status_code, 403)

    def test_who_may_change_a_comment(self):
        self.allow("uma", "inventory")
        self.allow("ben", "inventory")
        uma, ben = self.client("uma"), self.client("ben")
        self.assertEqual(self.say(uma, "stage left").json(), {"saved": 1, "skipped": 0})
        self.assertEqual(self.say(ben, "mine").json(), {"saved": 0, "skipped": 1})
        self.assertTrue(self.row(ben)["comment_locked"])
        self.assertEqual(self.say(uma, "stage right").json()["saved"], 1)
        self.assertIsNone(self.row(uma)["comment_admin_at"])
        self.say(self.boss, "checked")
        row = self.row(uma)
        self.assertEqual((row["comment"], row["comment_by"], row["comment_locked"]), ("checked", "uma", True))
        self.assertTrue(row["comment_admin_at"])
        self.assertEqual(self.say(uma, "again", MAC, OTHER).json(), {"saved": 1, "skipped": 1})
        self.say(self.boss, "locked", OTHER)
        self.assertEqual(self.say(ben, "no", OTHER).json()["skipped"], 1)

    def test_a_commented_device_stays_listed(self):
        self.say(self.boss, "amp")
        self.found = []
        self.assertEqual([d["mac"] for d in self.boss.get("/api/inventory/devices").json()["devices"]], [MAC])
        self.say(self.boss, "")
        self.assertEqual(self.boss.get("/api/inventory/devices").json()["devices"], [])

    def test_a_new_user_of_the_same_name_starts_without(self):
        self.allow("uma", "vendors")
        self.assertEqual(self.boss.post("/api/users/local/uma/delete", json={}).status_code, 200)
        self.assertEqual(self.boss.get("/api/security/features").json()["users"], {})

    def test_users_do_not_learn_who_wrote(self):
        self.allow("uma", "inventory")
        self.say(self.boss, "amp")
        self.assertEqual(self.row(self.client("uma"))["comment_by"], "")

    def test_unknown_devices_and_other_text(self):
        self.assertEqual(self.say(self.boss, "x", "00112233ffff").json(), {"saved": 0, "skipped": 1})
        self.assertEqual(self.say(self.boss, "x", "nonsense").status_code, 422)
        self.say(self.boss, "a\nb\x00c")
        self.assertEqual(self.row(self.boss)["comment"], "a b c")


if __name__ == "__main__":
    unittest.main()
