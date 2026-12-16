"""IGMP snooping: reading the NETGEAR tables, the overview and advice (read only, administrators only)."""
import unittest

from switch_overview import config, diag, igmp, snmp

from .test_core import BASE
from .test_topology import port, snap


def tables(**extra):
    w = {c: {} for c in snmp.COLUMNS}
    w[snmp.IF_NAME] = {str(i): f"0/{i}".encode() for i in range(1, 5)}
    w[snmp.IF_TYPE] = {str(i): 6 for i in range(1, 5)}
    w[snmp.IF_OPER] = {str(i): 1 for i in range(1, 5)}
    w[snmp.Q_VLAN_NAME] = {"10": b"a", "20": b"b", "30": b"c"}
    w.update(extra)
    return w


class ReadTest(unittest.TestCase):
    def test_switch_and_ports(self):
        sw = config.parse(BASE).switch("sw-1")
        w = tables(**{snmp.SNOOP_ON: {"1": 1}, snmp.SNOOP_QUERIER_ON: {"1": 2}, snmp.SNOOP_ROUTER: {"3.1": 1, "4.1": 2},
                      snmp.SNOOP_VLAN: {"10.1": 1, "20.1": 0, "30.1": 1}, snmp.SNOOP_QUERIER_VLAN: {"10.1": 1, "30.1": 0},
                      snmp.Q_GROUP_PORTS: {"10.1.0.94.0.1.1": b"\xa0", "10.1.0.94.0.1.2": b"\x80"}})
        out = snmp.build_snapshot(sw, {}, w, 1)
        self.assertEqual(out["igmp"], {"on": True, "querier_on": False, "vlans_on": [10, 30], "vlans_off": [20], "queriers": [10], "groups": 2})
        by = {p["port"]: p.get("mcast") for p in out["ports"]}
        self.assertEqual(by, {1: {"groups": 2}, 2: None, 3: {"router": True, "groups": 1}, 4: None})

    def test_mld_and_standard_router_ports(self):
        sw = config.parse(BASE).switch("sw-1")
        w = tables(**{snmp.SNOOP_ON: {"1": 1, "2": 2}, snmp.SNOOP_VLAN: {"10.1": 1, "10.2": 1, "20.2": 0}, snmp.SNOOP_ROUTER: {"2.2": 1},
                      snmp.Q_FORWARD_ALL_PORTS: {"10": b"\x10"}})
        out = snmp.build_snapshot(sw, {}, w, 1)
        self.assertEqual(out["igmp"]["mld"], {"on": False, "vlans_on": 1})
        by = {p["port"]: p.get("mcast") for p in out["ports"]}
        self.assertEqual((by[2], by[4]), ({"router6": True}, {"fwd_all": True}))
        self.assertEqual(by[1], None)
        w[snmp.Q_FORWARD_ALL_PORTS] = {"10": b"\x20"}                      # bridge port 3
        self.assertEqual({p["port"]: p.get("mcast") for p in snmp.build_snapshot(sw, {}, w, 1)["ports"]}[3], {"fwd_all": True})

    def test_nothing_read_gives_nothing(self):
        out = snmp.build_snapshot(config.parse(BASE).switch("sw-1"), {}, tables(), 1)
        self.assertNotIn("igmp", out)
        self.assertTrue(all("mcast" not in p for p in out["ports"]))


def row(name, **ig):
    s = snap(name, {**port(1), "mcast": {"groups": 30}, "stpx": {"bpdu": 4}, "neighbors": []}, {**port(2), "mcast": {"router": True}})
    s["snapshot"]["igmp"] = {"on": True, "querier_on": False, "vlans_on": [10], "vlans_off": [], "queriers": [], "groups": 40, **ig}
    return s


def cfg(*names):
    return config.parse({"sites": [{"name": "A", "switches": [{"name": n, "host": f"192.0.2.{i + 1}"} for i, n in enumerate(names)]}]})


class UnreadTest(unittest.TestCase):
    def test_an_unread_global_value_is_unknown_not_off(self):
        out = snmp.build_snapshot(config.parse(BASE).switch("sw-1"), {}, tables(**{snmp.SNOOP_VLAN: {"10.1": 1}}), 1)
        self.assertEqual((out["igmp"]["on"], out["igmp"]["querier_on"]), (None, None))
        titles = lambda on: [a["title"] for a in igmp.overview(cfg("one"), {"one": row("one", on=on)})["advice"]]
        self.assertNotIn("IGMP snooping is off", titles(None))
        self.assertIn("IGMP snooping is off", titles(False))


class OverviewTest(unittest.TestCase):
    def test_advice(self):
        result = igmp.overview(cfg("one", "two"), {"one": row("one", vlans_off=[20, 30]), "two": row("two", on=False)})
        titles = [a["title"] for a in result["advice"]]
        self.assertEqual(titles[0], "No IGMP querier found")            # a warning comes first
        for wanted in ("IGMP snooping is off", "VLANs with snooping off", "Static multicast router ports", "A switch is probably behind these client ports"):
            self.assertIn(wanted, titles)
        one = next(s for s in result["switches"] if s["id"] == "one")
        self.assertEqual((one["router_ports"], one["behind"], one["groups"]), ([2], [1], 40))

    def test_a_querier_silences_the_warning(self):
        result = igmp.overview(cfg("one"), {"one": row("one", queriers=[10])})
        self.assertNotIn("No IGMP querier found", [a["title"] for a in result["advice"]])

    def test_switches_without_data_are_left_out(self):
        s = snap("one", port(1))
        self.assertEqual(igmp.overview(cfg("one"), {"one": s})["switches"], [])


class DiagTest(unittest.TestCase):
    def test_static_router_ports_list_only_enabled_rows(self):
        table = {f"1.1.1.{p}.{v}.1": (1 if p == 17 and v in (10, 20) else 0) for p in (16, 17) for v in (10, 20, 30)}
        text = "\n".join(diag.static_router_report(table, {17: "1/0/17"}))
        self.assertIn("6 row(s) read, 2 enabled", text)
        self.assertIn("port 1/0/17: 2 VLAN(s): 10, 20", text)
        self.assertNotIn("port 16", text)
