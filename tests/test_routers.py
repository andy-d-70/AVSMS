"""MikroTik routers in the web UI, and the recorded browser sizes (python -m unittest -v)."""
import asyncio
import os
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from switch_overview import auth, config, demo, inventory, sizes, snmp, store, versions
from switch_overview.models import is_router
from switch_overview.web import create_app

PW = "correct-horse-battery"
DESCR = "RouterOS RB750Gr3"


async def poll(sw):
    if sw.kind != "router":
        return await demo.poll_switch(sw)
    return {"sys": {"name": sw.name, "descr": DESCR}, "model": "RouterOS", "kind": "router",
            "interfaces": [{"name": "vlan30", "type": "vlan", "comment": "office", "vlan": 30},
                           {"name": "ether1", "type": "ether", "oper": "up"}]}


class VersionTest(unittest.TestCase):
    def test_routeros_version_is_read(self):
        class Session:
            def __init__(self, sw): pass
            async def open(self): pass
            async def get(self, oids): return {snmp.SYS_DESCR: "RouterOS test", snmp._MTX_VERSION: "7.1.2"}
            async def walk(self, oid): return {}
        with mock.patch.object(snmp, "Session", Session):
            found = asyncio.run(snmp._poll_router(mock.Mock(model="")))
        self.assertEqual(found["hw"], {"firmware": "7.1.2"})
        self.assertEqual(store.summarize(found)["firmware"], "7.1.2")

    def test_routers_are_not_compared_for_older_firmware(self):
        status = {n: {"summary": {"model": "RouterOS", "firmware": v, "ifaces": []}} for n, v in (("a", "7.1"), ("b", "7.2"))}
        self.assertEqual(versions.older(status), set())


class NeighbourTest(unittest.TestCase):
    def test_what_the_router_discovered_is_put_on_its_interfaces(self):
        tables = {snmp.IF_NAME: {"1": "sfp1", "2": "ether1"},
                  snmp._MTX_NB_IF: {"1": 1, "2": 1, "3": 99},
                  snmp._MTX_NB_NAME: {"1": "core-a", "2": "core-a", "3": "elsewhere"},
                  snmp._MTX_NB_IP: {"1": "192.0.2.20", "2": bytes([192, 0, 2, 20])},
                  snmp._MTX_NB_MAC: {"1": bytes.fromhex("02005e100001"), "2": bytes.fromhex("02005e100001")}}
        self.assertEqual(snmp.router_neighbors(tables),
                         {"sfp1": [{"name": "core-a", "address": "192.0.2.20", "mac": "02:00:5e:10:00:01"}]})


class LinkChangeTest(unittest.TestCase):
    def test_old_sfp_levels_go_when_the_link_changes(self):
        port = {"oper": "down", "optic": {"rx": -3.0, "los": False, "tx": -2.0}}
        snmp.link_changed(port, "up")
        self.assertEqual(port["optic"], {"tx": -2.0})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        htp = os.path.join(self.tmp.name, "htpasswd")
        for name in ("alice", "viewer"):
            auth.set_htpasswd_user(htp, name, PW, rounds=4)
        self.cfg = config.parse({
            "database": os.path.join(self.tmp.name, "t.db"),
            "web": {"allowed_clients": ["192.0.2.0/24"], "tls": {"mode": "off"}},
            "auth": {"htpasswd": htp, "otp": "off"}, "admins": ["alice"], "snmp_defaults": {"community": "test-only"},
            "sites": [{"name": "Hall", "switches": [{"name": "sw-1", "host": "192.0.2.1"}],
                       "routers": [{"name": "gate", "host": "192.0.2.9"}]}]})
        self.app = create_app(self.cfg, poll_fn=poll)
        self.outer = TestClient(self.app, base_url="https://localhost", client=("192.0.2.50", 1000))
        self.outer.__enter__()

    def tearDown(self):
        self.outer.__exit__(None, None, None)
        self.tmp.cleanup()

    def client(self, user="alice"):
        c = TestClient(self.app, base_url="https://localhost", client=("192.0.2.50", 1000))
        self.assertEqual(c.post("/api/login", json={"username": user, "password": PW}).status_code, 200)
        return c


class RouterTest(Base):
    def test_a_router_of_the_file_is_polled_and_listed_apart(self):
        c = self.client()
        page = c.get("/api/switches/gate").json()
        self.assertEqual(page["data"]["interfaces"][0]["vlan"], 30)
        site = c.get("/api/sites").json()["sites"][0]
        self.assertEqual([s["id"] for s in site["switches"]], ["sw-1"])
        self.assertEqual([r["id"] for r in site["routers"]], ["gate"])

    def test_only_administrators_get_the_interfaces_for_the_tile(self):
        admin = self.client()
        admin.get("/api/switches/gate")
        admin.post("/api/roles", json={"name": "ops", "rights": []}, headers={"origin": "https://localhost"})
        admin.post("/api/grants", json={"kind": "user", "source": "htpasswd", "name": "viewer", "role": "ops",
                                        "sites": ["hall"]}, headers={"origin": "https://localhost"})
        seen = lambda c: c.get("/api/sites").json()["sites"][0]["routers"][0]["summary"]
        self.assertEqual(seen(admin)["ifaces"], [1])
        self.assertNotIn("ifaces", seen(self.client("viewer")))

    def test_the_real_poller_asks_routers_differently(self):
        with open(os.path.join(os.path.dirname(snmp.__file__), "web.py")) as fh:
            self.assertIn("snmp.poll_device", fh.read())

    def test_an_added_routeros_device_is_a_router(self):
        self.assertTrue(is_router("RouterOS", DESCR))
        self.assertFalse(is_router("GSM4248PX", "NETGEAR AV Line"))
        self.cfg.discovery_networks = ("192.0.2.0/24",)
        row = {"host": "192.0.2.20", "site_id": "hall", "site_name": "Hall", "switch_id": "edge", "switch_name": "edge",
               "snmp_from": inventory.DEFAULTS, "model": "RouterOS", "descr": DESCR}
        inventory.apply(self.cfg, [row])
        self.assertEqual(self.cfg.switch("edge").kind, "router")
        self.assertEqual(self.cfg.switch("gate").kind, "router")        # the file's one stays


class DatabaseCheckTest(Base):
    def test_only_on_demand_and_only_for_administrators(self):
        c, origin = self.client(), {"origin": "https://localhost"}
        self.assertIsNone(c.get("/api/status/database").json()["when"])
        found = c.post("/api/status/database", json={}, headers=origin).json()
        self.assertEqual(found["problems"], [])
        self.assertIn("switch_state", [t["name"] for t in found["tables"]])
        self.assertGreater(found["file_bytes"], 0)
        self.assertEqual(c.get("/api/status/database").json()["when"], found["when"])
        viewer = self.client("viewer")
        self.assertEqual(viewer.get("/api/status/database").status_code, 403)
        self.assertEqual(viewer.post("/api/status/database", json={}, headers=origin).status_code, 403)

    def test_a_damaged_file_is_reported_not_raised(self):
        from switch_overview import dbcheck
        path = os.path.join(self.tmp.name, "broken.db")
        with open(path, "wb") as fh:
            fh.write(b"this is no database " * 100)
        self.assertTrue(dbcheck.check(path)["problems"])


class SizeTest(Base):
    BODY = {"screen_w": 390, "screen_h": 844, "view_w": 390, "view_h": 700, "dpr": 3, "page": "sites", "height": 2100}
    UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Version/18.0 Mobile/15E148 Safari/604.1"

    def test_counted_per_size_without_names(self):
        viewer = self.client("viewer")
        for height in (2100, 1500):
            r = viewer.post("/api/client-size", json={**self.BODY, "height": height}, headers={"user-agent": self.UA})
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(viewer.get("/api/client-size").status_code, 403)
        row, = self.client().get("/api/client-size").json()["rows"]
        self.assertEqual((row["device"], row["browser"], row["count"], row["height"]), ("iPhone", "Safari", 2, 2100))
        self.assertNotIn("viewer", str(row))

    def test_only_sensible_values(self):
        c = self.client()
        for bad in ({"page": "<b>"}, {"view_w": 0}, {"dpr": 100}, {"extra": 1}):
            self.assertEqual(c.post("/api/client-size", json={**self.BODY, **bad}).status_code, 422, bad)
        self.assertEqual(sizes.agent("curl/8"), ("other", "other"))


class RouterTileTest(unittest.TestCase):
    def test_the_tile_gets_the_physical_interfaces(self):
        from switch_overview import store
        interfaces = [{"name": "ether1", "type": "ether", "oper": "up"}, {"name": "ether2", "type": "ether", "oper": "down"},
                      {"name": "v10", "type": "vlan", "oper": "up"}]
        self.assertEqual(store.summarize({"kind": "router", "interfaces": interfaces})["ifaces"], [1, 0])
        self.assertNotIn("ifaces", store.summarize({"ports": []}))


if __name__ == "__main__":
    unittest.main()
