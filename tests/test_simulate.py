"""User simulation, and exact vendor / neighbour names (python -m unittest -v)."""
import unittest
from unittest import mock

from switch_overview import clients

from .test_routers import PW, Base


class SimulateTest(Base):
    def start(self, client, name="viewer"):
        return client.post("/api/simulate", json={"source": "htpasswd", "username": name})

    def test_sees_as_the_user_does_and_changes_nothing(self):
        boss = self.client()
        self.assertEqual(self.start(boss).status_code, 200)
        me = boss.get("/api/me").json()
        self.assertEqual((me["user"], me["admin"], me["simulated_by"]), ("viewer", False, "alice"))
        self.assertEqual(boss.get("/api/sites").json(), self.client("viewer").get("/api/sites").json())
        self.assertEqual(boss.get("/api/users").status_code, 403)
        for path, body in (("/api/sites", {"name": "Annex"}), ("/api/me/password", {"current": PW, "new": PW + "x"}),
                           ("/api/freeze", {"frozen": True, "secret": PW})):
            self.assertEqual(boss.post(path, json=body).status_code, 403, path)
        self.assertEqual(boss.delete("/api/simulate").status_code, 200)
        me = boss.get("/api/me").json()
        self.assertEqual((me["user"], me["admin"], me["simulated_by"]), ("alice", True, None))

    def test_only_administrators_and_only_other_ordinary_users(self):
        self.assertEqual(self.start(self.client("viewer")).status_code, 403)
        boss = self.client()
        self.assertEqual(self.start(boss, "alice").status_code, 422)
        self.assertEqual(self.start(boss, "nobody").status_code, 404)

    def test_it_stays_with_one_session(self):
        boss, other = self.client(), self.client()
        self.start(boss)
        self.assertIsNone(other.get("/api/me").json()["simulated_by"])

class ExactNameTest(Base):
    def test_a_picked_name_is_not_read_as_a_pattern(self):
        def item(mac, vendor, lldp):
            return {"switch": "sw-1", "switch_name": "sw-1", "site": "Hall", "port": 1, "name": mac, "mac": mac, "ips": [],
                    "vendor": vendor, "dns": "", "lldp": lldp, "vlan": 1, "seen": 0, "uplink": False}
        items = [item("02", "Alpha Co., Ltd.", "core, left"), item("04", "Beta Ltd.", "core, right")]
        with mock.patch.object(clients, "items_for", return_value=items):
            c = self.client()
            for by, name in (("maker", "Alpha Co., Ltd."), ("neighbour", "core, left")):
                found = c.get("/api/vendors", params={"by": by, "q": name, "exact": 1}).json()["items"]
                self.assertEqual([i["mac"] for i in found], ["02"], by)


if __name__ == "__main__":
    unittest.main()
