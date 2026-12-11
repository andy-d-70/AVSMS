"""A router recognised by its own addresses; switch comments and hidden inventory rows (python -m unittest -v)."""
import unittest

from switch_overview import neighbors
from switch_overview.web import create_app  # noqa: F401  (the app the base class builds)

from .test_routers import Base


def router(*addresses):
    return {"snapshot": {"kind": "router", "sys": {"name": "same-name"},
                         "interfaces": [{"name": f"e{i}", "ips": [ip + "/24"], "mac": mac} for i, (ip, mac) in enumerate(addresses)]}}


class RouterNeighbourTest(Base):
    def test_recognised_by_any_of_its_addresses_unless_shared(self):
        names = neighbors.names_of({"gate": router(("198.51.100.5", "02:00:00:00:00:05"), ("198.51.100.4", "00:00:5e:00:01:01")),
                                    "other": router(("198.51.100.4", "00:00:5e:00:01:01"))})
        found = lambda **lldp: neighbors.known_switch(self.cfg, "sw-1", lldp, names)
        self.assertEqual(found(address="198.51.100.5"), "gate")
        self.assertEqual(found(chassis="02:00:00:00:00:05"), "gate")
        self.assertIsNone(found(address="198.51.100.4", chassis="00:00:5e:00:01:01"))     # the shared VRRP address
        self.assertIsNone(found(address="198.51.100.99"))


class InventoryNotesTest(Base):
    def test_comments_by_administrators_and_hidden_rows_per_user(self):
        admin, viewer = self.client(), self.client("viewer")
        self.assertEqual(viewer.post("/api/switch-comments", json={"ids": ["sw-1"], "text": "x"}).status_code, 403)
        self.assertEqual(admin.post("/api/switch-comments", json={"ids": ["sw-1", "gate", "nope"], "text": " rack\n 2 "}).json(), {"saved": 2})
        rows = {s["id"]: s["comment"] for s in admin.get("/api/inventory").json()["switches"]}
        self.assertEqual(rows, {"sw-1": "rack 2", "gate": "rack 2"})
        self.assertEqual(admin.post("/api/inventory/hidden", json={"kind": "switch", "items": ["gate"], "hidden": True}).status_code, 200)
        admin.post("/api/inventory/hidden", json={"kind": "device", "items": ["020000000001", "not a mac"], "hidden": True})
        self.assertEqual(admin.get("/api/inventory").json()["hidden"], {"switch": ["gate"], "device": ["020000000001"]})
        admin.post("/api/inventory/hidden", json={"kind": "switch", "items": ["gate"], "hidden": False})
        self.assertEqual(admin.get("/api/inventory").json()["hidden"]["switch"], [])
        admin.post("/api/switch-comments", json={"ids": ["sw-1"], "text": ""})
        self.assertEqual({s["id"]: s["comment"] for s in admin.get("/api/inventory").json()["switches"]}["sw-1"], "")
        self.assertEqual(viewer.post("/api/inventory/hidden", json={"kind": "switch", "items": ["gate"], "hidden": True}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
