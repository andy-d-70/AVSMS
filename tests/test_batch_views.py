"""Bulk intercom actions, declared standby links, VRRP/CARP addresses, vendor list figures, VLAN types."""
import unittest

from switch_overview import neighbors, topology, vlans

from .test_routers import Base

ORIGIN = {"origin": "https://localhost"}
VIRTUAL = "00:00:5e:00:01:07"


class BatchTest(Base):
    def test_messages_acknowledged_and_deleted_together(self):
        admin, viewer = self.client(), self.client("viewer")
        for text in ("one", "two", "three"):
            admin.post("/api/intercom/announce", json={"to": "all", "text": text}, headers=ORIGIN)
        ids = [m["id"] for m in viewer.get("/api/intercom").json()["items"] if m["kind"] == "announce"]
        send = lambda c, what, which: c.post(f"/api/intercom/bulk/{what}", json={"ids": which}, headers=ORIGIN)
        got = send(viewer, "ack", ids[:2] + [999]).json()["items"]
        self.assertEqual(sorted(m["acked"] for m in got if m["id"] in ids), [False, True, True])
        send(viewer, "delete", ids)                     # not theirs: nothing goes
        self.assertEqual(len([m for m in admin.get("/api/intercom").json()["items"] if m["id"] in ids]), 3)
        self.assertEqual(send(admin, "delete", ids[:2]).status_code, 200)
        self.assertEqual([m["id"] for m in admin.get("/api/intercom").json()["items"] if m["id"] in ids], ids[2:])
        self.assertEqual(send(admin, "delete", []).status_code, 422)

    def test_declared_link(self):
        admin, viewer = self.client(), self.client("viewer")
        for sid in ("gate", "sw-1"):
            admin.get(f"/api/switches/{sid}")
        port = admin.get("/api/switches/sw-1").json()["data"]["ports"][0]["port"]
        body = {"router_id": "gate", "router_port": "ether1", "switch_id": "sw-1", "switch_port": port}
        post = lambda c, b: c.post("/api/declared-links", json=b, headers=ORIGIN)
        self.assertEqual(post(viewer, body).status_code, 403)
        self.assertEqual(post(admin, {**body, "router_port": "ether9"}).status_code, 422)
        self.assertEqual(post(admin, {**body, "switch_port": 9999}).status_code, 422)
        self.assertEqual(post(admin, {**body, "router_id": "sw-1"}).status_code, 404)
        self.assertEqual(post(admin, body).status_code, 200)
        link = [l for l in admin.get("/api/topology").json()["links"] if l.get("declared")]
        self.assertEqual([(l["a"], l["b"], l["a_name"], l["b_port"]) for l in link], [("gate", "sw-1", "ether1", port)])
        on_port = lambda c: [p.get("declared") for p in c.get("/api/switches/sw-1").json()["data"]["ports"] if p["port"] == port]
        self.assertEqual([(d["router_id"], d["interface"]) for d in on_port(admin)[0]], [("gate", "ether1")])
        self.assertEqual(admin.delete(f"/api/declared-links/{link[0]['declared']}", headers=ORIGIN).status_code, 200)
        self.assertEqual([l for l in admin.get("/api/topology").json()["links"] if l.get("declared")], [])

    def test_vendor_rows_can_be_hidden(self):
        admin = self.client()
        r = admin.post("/api/inventory/hidden", json={"kind": "vendor", "items": ["Acme, Inc."], "hidden": True}, headers=ORIGIN)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(admin.get("/api/vendors").json()["hidden"]["vendor"], ["Acme, Inc."])

    def test_a_type_stays_when_the_colour_goes_back_to_default(self):
        admin = self.client()
        admin.post("/api/vlan-colors", json={"colors": {"30": "#112233"}, "types": {"30": "audio"}}, headers=ORIGIN)
        admin.delete("/api/vlan-colors?vlan=30", headers=ORIGIN)
        self.assertEqual(admin.get("/api/sites").json()["vlan_types"], {"30": "audio"})
        admin.post("/api/vlan-colors", json={"manual": True, "colors": {"30": "#445566"}}, headers=ORIGIN)
        self.assertEqual(admin.get("/api/sites").json()["vlan_types"], {"30": "audio"})


class VirtualAddressTest(unittest.TestCase):
    ROUTER = {"kind": "router", "interfaces": [
        {"name": "ether1", "mac": "02:00:00:00:00:01", "ips": ["192.0.2.2/24"]},
        {"name": "vrrp1", "mac": VIRTUAL.upper(), "ips": ["192.0.2.1/32"]}]}

    def test_shared_addresses_name_no_device(self):
        self.assertTrue(neighbors.virtual_mac(VIRTUAL))
        self.assertEqual(neighbors.virtual_addresses(self.ROUTER), {"192.0.2.1"})
        self.assertEqual(neighbors.router_addresses(self.ROUTER), ["02:00:00:00:00:01", "192.0.2.2"])

    def test_an_entry_at_a_shared_address_is_the_router_that_holds_it(self):
        sw = lambda i, host: type("Sw", (), {"id": i, "host": host, "kind": "router"})()
        all_ = {"vip": sw("vip", "192.0.2.1"), "real": sw("real", "192.0.2.2")}
        cfg = type("Cfg", (), {"all_switches": lambda self: all_.values(), "switch": lambda self, i: all_.get(i)})()
        rows = {i: {"snapshot": self.ROUTER} for i in all_}
        self.assertEqual(topology.shared_entries(cfg, rows), {"vip": "real"})

    def test_vendor_figures(self):
        item = {"vendor": "Acme", "site": "Hall", "switch": "sw-1", "vlan": 30, "seen": 5}
        rows = vlans.summed([item, {**item, "vlan": None, "seen": None}, {**item, "vendor": ""}], "vendor")
        self.assertEqual(rows, [{"name": "Acme", "count": 2, "seen": 0,
                                 "sites": {"Hall": {"count": 2, "switches": ["sw-1"], "vlans": [30]}}}])

    def test_a_declared_link_the_switch_hears_is_an_uplink_in_use(self):
        sw = type("Sw", (), {"id": "s", "name": "Core", "kind": "switch", "host": "192.0.2.10"})()
        router = type("Sw", (), {"id": "r", "name": "Router", "kind": "router", "host": "192.0.2.2"})()
        all_ = {"s": sw, "r": router}
        cfg = type("Cfg", (), {"all_switches": lambda self: all_.values(), "switch": lambda self, i: all_.get(i), "disabled": {}})()
        rows = {"r": {"summary": {"sys_name": "gw"}, "snapshot": self.ROUTER}, "s": {"snapshot": {"ports": [
            {"port": 1, "oper": "up", "neighbors": [{"sys_name": "gw", "address": "192.0.2.2", "port_id": "vrrp1"}]},
            {"port": 2, "oper": "up", "neighbors": []}]}}}
        link = lambda i, port: {"id": i, "router_id": "r", "router_port": "ether1", "switch_id": "s", "switch_port": port}
        found = topology.router_uplinks(cfg, rows, [link(1, 1), link(2, 2)], "r")
        self.assertEqual([(u["port"], u["interface"], u["declared"], u.get("active")) for u in found],
                         [(1, "ether1", 1, True), (2, "ether1", 2, None)])
        data = {"nodes": [{"id": "r"}, {"id": "s"}], "links": [{"a": "s", "b": "r", "a_port": 1, "b_port": None}]}
        topology.add_declared(data, cfg, rows, [link(1, 1)], True)
        self.assertEqual([(l.get("declared"), l.get("b_name")) for l in data["links"]], [(None, "ether1")])

    def test_declared_link_on_the_switch_port_shows_only_what_the_viewer_may_see(self):
        router = type("Sw", (), {"id": "r", "name": "Router"})()
        seen = lambda known: type("Cfg", (), {"switch": lambda self, i: known.get(i)})()
        link = [{"router_id": "r", "router_port": "ether1", "switch_id": "s", "switch_port": 1}]
        for known, admin, port, want in (({"r": router}, True, {"port": 1}, ["ether1"]),
                                         ({"r": router}, False, {"port": 1}, [""]),
                                         ({}, False, {"port": 1}, None),
                                         ({"r": router}, False, {"port": 1, "access": "outside"}, None)):
            topology.declared_on(seen(known), link, "s", [port], admin)
            self.assertEqual([d["interface"] for d in port["declared"]] if "declared" in port else None, want)

    def test_declared_link_is_down_without_a_port(self):
        data = {"nodes": [{"id": "r"}, {"id": "s"}], "links": []}
        cfg = type("Cfg", (), {"disabled": {}})()
        rows = {"r": {"snapshot": self.ROUTER}, "s": {"snapshot": {"ports": [{"port": 1, "oper": "down"}]}}}
        topology.add_declared(data, cfg, rows, [{"id": 1, "router_id": "r", "router_port": "ether1",
                                                 "switch_id": "s", "switch_port": 1}], False)
        self.assertFalse(data["links"][0]["up"])
        self.assertNotIn("a_name", data["links"][0])
