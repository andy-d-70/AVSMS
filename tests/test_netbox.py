"""NetBox export, PoE totals, router details and the change number (python -m unittest -v)."""
import csv
import io
import unittest
import zipfile

from switch_overview import netbox, snmp
from switch_overview.store import Store, summarize
from switch_overview.web import create_app  # noqa: F401  (the app the base class builds)

from .test_routers import Base
from .test_web import grant


def port(n, **more):
    return {"port": n, "name": f"0/{n}", "media": "copper", "admin": "up", "oper": "up", "speed": 1000,
            "untagged": [1], "tagged": [], "neighbors": [], **more}


def snapshot(name, neighbour, **more):
    return {"model": "M4250-10G2XF-PoE+", "sys": {"name": name}, "vlans": {"1": "Default", "30": "Audio", "31": "Audio"},
            "ports": [port(1, alias="=2+3", tagged=[30, 31], neighbors=[{"sys_name": neighbour}]),
                      port(9, media="fiber", oper="down", speed=0, untagged=[])], **more}


class ExportTest(Base):
    def rows(self):
        return {"sw-1": {"snapshot": snapshot("sw-1", "gate", hw={"serial": "S1"}), "error": None},
                "gate": {"snapshot": {"kind": "router", "model": "RouterOS", "sys": {"name": "gate"},
                                      "interfaces": [{"name": "vlan30", "type": "vlan", "comment": "office"}]}, "error": None}}

    def read(self, made, suffix):
        name = next(n for n in made if n.endswith(f"-{suffix}.csv"))
        return list(csv.DictReader(io.StringIO(made[name])))

    def test_files(self):
        made = netbox.files(self.cfg, self.rows())
        devices = {d["name"]: d for d in self.read(made, "devices")}
        self.assertEqual((devices["sw-1"]["serial"], devices["sw-1"]["site"], devices["gate"]["role"]), ("S1", "Hall", "Router"))
        ports = [p for p in self.read(made, "interfaces") if p["device"] == "sw-1"]
        self.assertEqual((ports[0]["mode"], ports[0]["untagged_vlan"], ports[0]["tagged_vlans"], ports[0]["vlan_group"]),
                         ("tagged", "1", "30,31", "Hall VLANs"))
        self.assertEqual(ports[0]["description"], "'=2+3")                 # no formulas in a spreadsheet
        self.assertEqual((ports[1]["type"], ports[1]["mode"]), ("10gbase-x-sfpp", ""))
        names = [v["name"] for v in self.read(made, "vlans")]
        self.assertEqual(len(names), len(set(names)))                      # unique inside a group
        self.assertNotIn("-cables.csv", " ".join(made))                    # the router end has no port

    def test_a_cable_needs_both_ends(self):
        rows = self.rows()
        rows["gate"] = {"snapshot": snapshot("gate", "sw-1"), "error": None}
        cables = self.read(netbox.files(self.cfg, rows), "cables")
        self.assertEqual(len(cables), 1)
        self.assertEqual({cables[0]["side_a_device"], cables[0]["side_b_device"]}, {"sw-1", "gate"})

    def test_download_is_for_administrators(self):
        grant(self.cfg, "viewer", sites=("hall",))
        self.assertEqual(self.client("viewer").get("/api/export/netbox").status_code, 403)
        r = self.client().get("/api/export/netbox")
        self.assertEqual(r.headers["content-type"], "application/zip")
        self.assertIn("README.txt", zipfile.ZipFile(io.BytesIO(r.content)).namelist())


class RouterDetailTest(Base):
    def test_only_administrators_get_interfaces(self):
        grant(self.cfg, "viewer", sites=("hall",))
        admin, viewer = self.client(), self.client("viewer")
        self.assertTrue(admin.get("/api/switches/gate").json()["data"]["interfaces"])
        self.assertEqual(viewer.get("/api/switches/gate").json()["data"]["interfaces"], [])

    def test_standard_tables_complete_the_list(self):
        w = {snmp._MTX_IF_NAME: {"1": b"ether1", "2": b"vlan30"}, snmp._MTX_IF_TYPE: {"1": b"ether", "2": b"vlan"},
             snmp.IF_NAME: {"5": b"ether1", "6": b"vlan30"}, snmp.IF_OPER: {"5": 1, "6": 2}, snmp.IF_HIGH_SPEED: {"5": 1000},
             snmp.IF_MAC: {"5": bytes([2, 0, 0, 0, 0, 1])}, snmp.IP_IF: {"192.0.2.9": 6},
             snmp.IP_MASK: {"192.0.2.9": bytes([255, 255, 255, 0])}}
        first, second = snmp.router_interfaces(w)
        self.assertEqual((first["oper"], first["speed"], first["mac"]), ("up", 1000, "02:00:00:00:00:01"))
        self.assertEqual((second["vlan"], second["ips"]), (30, ["192.0.2.9/24"]))
        w.pop(snmp._MTX_IF_NAME)                                     # no table of its own: the standard names
        self.assertEqual([i["name"] for i in snmp.router_interfaces(w)], ["ether1", "vlan30"])


class PoeAndChangeTest(Base):
    def test_budget_reaches_summary_and_inventory(self):
        data = {"ports": [], "poe_budget": {"total": 240, "used": 30}}
        self.assertEqual(summarize(data)["poe"], {"total": 240, "used": 30})
        self.assertNotIn("poe", summarize({"ports": []}))
        store = Store(self.cfg.database)
        store.save_ok("sw-1", 1.0, data)
        row = store.inventory_rows()["sw-1"]
        store.close()
        self.assertEqual((row["poe_budget"], row["poe_used"]), (240, 30))

    def test_the_change_number_follows_changes_only(self):
        c = self.client()
        number = lambda: c.get("/api/health").json()["changes"]
        before = number()
        c.post("/api/client-size", json={"screen_w": 390, "screen_h": 844, "view_w": 390, "view_h": 700, "dpr": 3,
                                         "page": "sites", "height": 2100})
        self.assertEqual(number(), before)                           # not a change anybody would see
        self.assertEqual(c.post("/api/sites", json={"name": "Annex"}).status_code, 200)
        self.assertGreater(number(), before)
