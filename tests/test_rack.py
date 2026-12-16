"""The optional rack label of a switch, and how often client devices are rewritten."""
import os
import tempfile
import unittest

from switch_overview.store import Store

from . import test_roles


class RackTest(test_roles.Base):
    def rack(self, client, switch="one"):
        return client.get(f"/api/switches/{switch}").json()["rack"]

    def test_set_shown_and_cleared(self):
        self.assertEqual(self.boss.post("/api/switches/one/rack", json={"rack": "  Rack   12 "}).status_code, 200)
        self.assertEqual(self.rack(self.boss), "Rack 12")
        sites = {sw["id"]: sw["rack"] for s in self.boss.get("/api/sites").json()["sites"] for sw in s["switches"]}
        self.assertEqual(sites, {"one": "Rack 12", "two": ""})
        self.boss.post("/api/switches/one/rack", json={"rack": ""})
        self.assertEqual(self.rack(self.boss), "")

    def test_refused(self):
        self.assertEqual(self.boss.post("/api/switches/one/rack", json={"rack": "x" * 33}).status_code, 422)
        self.assertEqual(self.boss.post("/api/switches/one/rack", json={"rack": "a\u0007"}).status_code, 422)
        self.assertEqual(self.boss.post("/api/switches/none/rack", json={"rack": "a"}).status_code, 404)
        evil = {"Origin": "https://evil.example"}
        self.assertEqual(self.boss.post("/api/switches/one/rack", json={"rack": "a"}, headers=evil).status_code, 403)

    def test_only_with_the_discover_right_of_that_site(self):
        self.view_both()
        self.assertEqual(self.walt.post("/api/switches/one/rack", json={"rack": "a"}).status_code, 403)
        self.role("finder", ["discover"], ["hall"])
        self.assertEqual(self.walt.post("/api/switches/one/rack", json={"rack": "a"}).status_code, 200)
        self.assertEqual(self.walt.post("/api/switches/two/rack", json={"rack": "a"}).status_code, 404)


class ClientWriteTest(unittest.TestCase):
    def test_an_unchanged_device_is_not_rewritten_by_quick_repolls(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(os.path.join(tmp.name, "t.db"))

        def seen(port, when):
            store.clients_save("sw", {"macs": [(1, "aa", port)], "arp": [("aa", "192.0.2.9")]}, when, fresh_s=300)
            rows, _ = store.clients_all()
            address = store._db.execute("SELECT seen FROM client_addresses").fetchone()[0]
            return rows["aa"][0][1], rows["aa"][0][4], address

        self.assertEqual(seen(3, 1000), (3, 1000, 1000))
        self.assertEqual(seen(3, 1010), (3, 1000, 1000))        # nothing new: left as it is
        self.assertEqual(seen(4, 1020), (4, 1020, 1000))        # moved: written at once
        self.assertEqual(seen(4, 1400), (4, 1400, 1400))        # old enough: seen again


if __name__ == "__main__":
    unittest.main()
