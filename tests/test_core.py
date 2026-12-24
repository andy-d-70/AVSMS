"""Unit tests (stdlib unittest, no switches needed): python -m unittest -v"""
import asyncio
import time
import unittest

from switch_overview import config, demo, snmp
from switch_overview.poller import Poller
from switch_overview.store import Store

BASE = {"sites": [{"name": "Site A", "switches": [
    {"name": "SW 1", "host": "192.0.2.1", "model": "M4250-10G2F-PoE+"},
    {"name": "SW 2", "host": "sw2.example.net", "snmp": {"community": "x"}}]}]}


class ConfigTest(unittest.TestCase):
    def test_parse(self):
        cfg = config.parse({**BASE, "vlan_colors": {10: "#AABBCC"}})
        self.assertEqual([s.id for s in cfg.all_switches()], ["sw-1", "sw-2"])
        self.assertEqual(cfg.switch("sw-2").snmp.community, "x")
        self.assertEqual(cfg.vlan_colors, {10: "#aabbcc"})
        self.assertEqual(cfg.poll_interval_s, 900)

    def test_community_not_in_repr(self):
        cfg = config.parse(BASE)
        self.assertNotIn("public", repr(cfg.switch("sw-1")))

    def test_rejects(self):
        bad = [
            {"unknown": 1},
            {"sites": [{"name": "A", "switches": [{"host": "bad host;rm"}]}]},
            {"sites": [{"name": "A", "switches": [{"host": "192.0.2.1"}, {"host": "192.0.2.1"}]}]},
            {"vlan_colors": {5000: "#000000"}},
            {"vlan_colors": {10: "red"}},
            {"snmp_defaults": {"version": "3"}},
            {"poll_interval_minutes": 0},
        ]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(config.ConfigError):
                config.parse(raw)

    def test_snmp_versions(self):
        v3 = {"version": 3, "user": "mon", "auth_protocol": "sha256", "auth_key": "authkey123",
              "priv_protocol": "aes", "priv_key": "privkey123"}
        cfg = config.parse({"snmp_defaults": {"community": "c1"}, "sites": [{"name": "S", "switches": [
            {"name": "a", "host": "192.0.2.1"},                                   # default v2c
            {"name": "b", "host": "192.0.2.2", "snmp": v3},                       # authPriv
            {"name": "c", "host": "192.0.2.3", "snmp": {"version": "3", "user": "ro"}},  # noAuthNoPriv
            {"name": "d", "host": "192.0.2.4", "snmp": {**v3, "priv_protocol": "none", "priv_key": None}}]}]})
        lv = {s.id: s.snmp.level for s in cfg.all_switches()}
        self.assertEqual(lv, {"a": "v2c", "b": "v3 authPriv (SHA256/AES)", "c": "v3 noAuthNoPriv",
                              "d": "v3 authNoPriv (SHA256)"})
        self.assertEqual(cfg.switch("a").snmp.community, "c1")
        self.assertEqual(config.parse({"sites": []}).sites, [])         # nothing set: fine
        self.assertNotIn("authkey123", repr(cfg.switch("b")))
        bad = [
            {"version": 3},                                                     # no user
            {"version": 3, "user": "u", "auth_protocol": "SHA"},                # no auth key
            {"version": 3, "user": "u", "auth_protocol": "SHA", "auth_key": "short"},
            {"version": 3, "user": "u", "priv_protocol": "AES", "priv_key": "privkey123"},  # priv w/o auth
            {"version": 3, "user": "u", "auth_protocol": "SHA", "auth_key": "authkey123", "priv_protocol": "AES"},
            {"version": 3, "user": "u", "auth_protocol": "ROT13", "auth_key": "authkey123"},
            {"version": 1, "community": "x"},
            {"version": 3, "user": "u", "auth_key": "authkey123"},              # key without protocol
        ]
        for snmp in bad:
            with self.subTest(snmp=snmp), self.assertRaises(config.ConfigError):
                config.parse({"sites": [{"name": "S", "switches": [{"host": "192.0.2.9", "snmp": snmp}]}]})

    def test_snmp_engines_per_credentials(self):
        cfg = config.parse({"sites": [{"name": "S", "switches": [
            {"name": "a", "host": "192.0.2.1", "snmp": {"version": 3, "user": "u", "auth_protocol": "SHA", "auth_key": "key-one-11"}},
            {"name": "b", "host": "192.0.2.2", "snmp": {"version": 3, "user": "u", "auth_protocol": "SHA", "auth_key": "key-two-22"}},
            {"name": "c", "host": "192.0.2.3"}, {"name": "d", "host": "192.0.2.4"}]}]})
        keys = [snmp._auth_data(s.snmp)[0] for s in cfg.all_switches()]
        self.assertNotEqual(keys[0], keys[1])      # same user, other key -> own engine
        self.assertEqual(keys[2], keys[3])         # v2c shares one engine

    def test_parse_ports(self):
        self.assertEqual(config.parse_ports("1-3, 7"), (1, 2, 3, 7))


class SnmpParseTest(unittest.TestCase):
    def test_explain(self):
        self.assertIn("wrong auth_key", snmp.explain(ConnectionError("Wrong SNMP PDU digest")))
        self.assertEqual(snmp.explain(ConnectionError("other")), "other")

    def test_portlist(self):
        self.assertEqual(snmp.portlist(b"\x80\x01"), [1, 16])
        self.assertEqual(snmp.portlist(b"\xc0"), [1, 2])
        self.assertEqual(snmp.portlist(b""), [])

    def test_build_snapshot_vlans(self):
        sw = config.parse(BASE).switch("sw-1")
        names = {1: b"0/1", 2: b"0/2", 3: b"0/3", 100: b"lag 1"}
        w = {c: {} for c in snmp.COLUMNS}
        w[snmp.IF_NAME] = {str(k): v for k, v in names.items()}
        w[snmp.IF_TYPE] = {"1": 6, "2": 6, "3": 6, "100": 161}
        w[snmp.IF_OPER] = {"1": 1, "2": 2, "3": 1}
        w[snmp.IF_ADMIN] = {"1": 1, "2": 1, "3": 1}
        w[snmp.Q_PVID] = {"1": 10, "2": 20, "3": 1}
        w[snmp.Q_VLAN_NAME] = {"10": b"Dante", "20": b"Video"}
        # VLAN 10: ports 1,3 member, port 1 untagged; VLAN 20: ports 2,3, port 2 untagged
        w[snmp.Q_CUR_EGRESS] = {"0.10": b"\xa0", "0.20": b"\x60"}
        w[snmp.Q_CUR_UNTAGGED] = {"0.10": b"\x80", "0.20": b"\x40"}
        snap = snmp.build_snapshot(sw, {}, w, 5)
        ports = {p["port"]: p for p in snap["ports"]}
        self.assertEqual(sorted(ports), [1, 2, 3])          # LAG skipped
        self.assertEqual((ports[1]["untagged"], ports[1]["tagged"]), ([10], []))
        self.assertEqual((ports[2]["untagged"], ports[2]["tagged"]), ([20], []))
        self.assertEqual((ports[3]["untagged"], ports[3]["tagged"]), ([], [10, 20]))
        self.assertEqual(snap["vlans"], {"10": "Dante", "20": "Video"})
        self.assertEqual(ports[1]["media"], "copper")

    def test_m4300_48x(self):
        """Ports, a CPU interface, a LAG and a VLAN interface (made-up numbers)."""
        sw = config.parse({"sites": [{"name": "S", "switches": [{"host": "192.0.2.9"}]}]}).sites[0].switches[0]
        w = {c: {} for c in snmp.COLUMNS}
        indexes = [*range(1, 49), 901, 902, 903]
        w[snmp.IF_TYPE] = {str(i): 6 if i <= 48 else {901: 1, 902: 161, 903: 135}[i] for i in indexes}
        w[snmp.IF_NAME] = {str(i): f"1/0/{i}".encode() for i in range(1, 49)}
        w[snmp.ENT_MODEL] = {"1": b"", "2": b"M4300-48X", "3": b"M4300-48X"}
        snap = snmp.build_snapshot(sw, {}, w, 5)
        self.assertEqual((snap["model"], [p["port"] for p in snap["ports"]]), ("M4300-48X", list(range(1, 49))))
        self.assertEqual([p["port"] for p in snap["ports"] if p["media"] == "combo"], [45, 46, 47, 48])
        self.assertEqual({p["media"] for p in snap["ports"][:44]}, {"copper"})

    def test_several_neighbors_on_one_port(self):
        w = {c: {} for c in snmp.COLUMNS}
        # port 1: a router announcing two interfaces, and a second device
        w[snmp.LLDP_REM_SYS_NAME] = {"0.1.1": b"router", "0.1.2": b"router", "0.1.3": b"desk"}
        w[snmp.LLDP_REM_CHASSIS_ID] = {"0.1.1": b"R", "0.1.2": b"R", "0.1.3": b"D"}
        w[snmp.LLDP_REM_PORT_ID] = {"0.1.1": b"vlan10", "0.1.3": b"eth0"}
        w[snmp.LLDP_REM_PORT_DESC] = {"0.1.2": b"vlan20"}
        w[snmp.LLDP_REM_MAN_ADDR] = {"0.1.3.1.4.192.0.2.9": 2}
        router, desk = snmp.lldp_neighbors(w)[1]
        self.assertEqual((router["sys_name"], router["entries"]), ("router", 2))
        self.assertNotIn("address", router)                        # the desk's, not the router's
        self.assertEqual(desk, {"sys_name": "desk", "port_id": "eth0", "address": "192.0.2.9"})

    def test_of_several_addresses_the_management_one_counts(self):
        w = {c: {} for c in snmp.COLUMNS}
        w[snmp.LLDP_REM_SYS_NAME] = {"0.1.1": b"router", "0.1.2": b"router"}
        w[snmp.LLDP_REM_CHASSIS_ID] = {"0.1.1": b"R", "0.1.2": b"R"}
        w[snmp.LLDP_REM_MAN_ADDR] = {"0.1.1.1.4.198.51.100.2": 2, "0.1.2.1.4.203.0.113.2": 2, "0.1.2.1.4.192.0.2.9": 2}
        self.assertEqual(snmp.lldp_neighbors(w, "192.0.2.1")[1][0]["address"], "192.0.2.9")
        self.assertEqual(snmp.lldp_neighbors(w)[1][0]["address"], "198.51.100.2")

    def test_an_access_point_stays_one_when_its_entries_are_merged(self):
        w = {c: {} for c in snmp.COLUMNS}
        w[snmp.LLDP_REM_SYS_NAME] = {"0.1.1": b"ap", "0.1.2": b"ap"}
        w[snmp.LLDP_REM_CHASSIS_ID] = {"0.1.1": b"A", "0.1.2": b"A"}
        w[snmp.LLDP_REM_PORT_ID] = {"0.1.1": b"eth0"}           # the fuller entry says nothing of its kind
        w[snmp.LLDP_REM_PORT_DESC] = {"0.1.1": b"uplink"}
        w[snmp.LLDP_REM_CAPS] = {"0.1.2": bytes([0x10])}
        self.assertTrue(snmp.lldp_neighbors(w)[1][0]["ap"])

    def test_capabilities_sent_as_two_octets_with_an_empty_first_one(self):
        w = {c: {} for c in snmp.COLUMNS}
        w[snmp.LLDP_REM_SYS_NAME] = {"0.1.1": b"ap", "0.2.1": b"core", "0.3.1": b"ap2"}
        w[snmp.LLDP_REM_CAPS] = {"0.1.1": bytes([0x00, 0x30]), "0.2.1": bytes([0x00, 0x28]), "0.3.1": bytes([0x30, 0x00])}
        found = snmp.lldp_neighbors(w)
        self.assertEqual([(found[n][0].get("ap"), found[n][0].get("bridge")) for n in (1, 2, 3)],
                         [(True, None), (None, True), (True, None)])

    def test_a_port_without_a_link_shows_no_neighbour(self):
        seen = [{"sys_name": "old"}]
        for port, left in (({"admin": "up", "oper": "down"}, []), ({"admin": "down", "oper": "up"}, []), ({"admin": "up", "oper": "up"}, seen)):
            self.assertEqual(snmp.settle({**port, "neighbors": list(seen)})["neighbors"], left)

    def test_a_chassis_mac_written_as_text_counts(self):
        w = {c: {} for c in snmp.COLUMNS}
        w[snmp.LLDP_REM_SYS_NAME] = {"0.1.1": b"a", "0.2.1": b"b", "0.3.1": b"c"}
        w[snmp.LLDP_REM_CHASSIS_ID] = {"0.1.1": b"02:00:00:00:00:0A", "0.2.1": b"02-00-00-00-00-0b", "0.3.1": b"not a mac"}
        found = snmp.lldp_neighbors(w)
        self.assertEqual([found[n][0].get("chassis") for n in (1, 2, 3)], ["02:00:00:00:00:0a", "02:00:00:00:00:0b", None])

    def test_neighbor_limit(self):
        w = {snmp.LLDP_REM_SYS_NAME: {f"0.1.{i}": f"d{i}".encode() for i in range(200)}}
        self.assertEqual(len(snmp.lldp_neighbors(w)[1]), snmp.MAX_NEIGHBORS)

    def test_spanning_tree_state(self):
        sw = config.parse(BASE).switch("sw-1")
        w = {c: {} for c in snmp.COLUMNS}
        w[snmp.IF_NAME] = {str(i): f"0/{i}".encode() for i in range(1, 5)}
        w[snmp.IF_TYPE] = {str(i): 6 for i in range(1, 5)}
        w[snmp.IF_OPER] = {"1": 1, "2": 1, "3": 2, "4": 1}
        w[snmp.NETGEAR_STP_STATE] = {"1": 1, "2": 3, "3": 1}
        ports = snmp.build_snapshot(sw, {}, w, 1)["ports"]
        self.assertEqual([p["stp"] for p in ports], ["blocked", "forwarding", None, None])

    def test_text_sanitized(self):
        self.assertEqual(snmp.text(b"\x1b[2Jevil\x00 "), "[2Jevil")
        self.assertEqual(len(snmp.text(b"a" * 1000)), snmp.MAX_TEXT)

    def test_static_fallback(self):
        sw = config.parse(BASE).switch("sw-1")
        w = {c: {} for c in snmp.COLUMNS}
        w[snmp.IF_NAME], w[snmp.IF_TYPE] = {"1": b"0/1"}, {"1": 6}
        w[snmp.Q_STATIC_EGRESS], w[snmp.Q_STATIC_UNTAGGED] = {"30": b"\x80"}, {"30": b"\x00"}
        snap = snmp.build_snapshot(sw, {}, w, 1)
        self.assertEqual(snap["ports"][0]["tagged"], [30])


class PollerTest(unittest.TestCase):
    def test_store_and_refresh(self):
        cfg = config.parse({**BASE, "demo": True, "refresh_on_view_seconds": 60})
        store = Store(":memory:")
        calls = []

        async def fake(sw):
            calls.append(sw.id)
            await asyncio.sleep(0.05)
            if sw.id == "sw-2":
                raise ConnectionError("timeout")
            return await demo.poll_switch(sw)

        async def run():
            p = Poller(cfg, store, fake)
            # 5 parallel views of the same switch -> exactly one poll
            rows = await asyncio.gather(*[p.refresh("sw-1") for _ in range(5)])
            self.assertEqual(calls.count("sw-1"), 1)
            self.assertTrue(all(r["snapshot"] for r in rows))
            await p.refresh("sw-1")                      # fresh -> no new poll
            self.assertEqual(calls.count("sw-1"), 1)
            # failure keeps last good snapshot
            await p.poll(cfg.switch("sw-1"))
            await p.refresh("sw-2")
            self.assertEqual(store.get("sw-2")["error"], "timeout")
            self.assertIsNone(store.get("sw-2")["snapshot"])
            self.assertIsNone(await p.refresh("nope"))

        asyncio.run(run())
        snap = store.get("sw-1")
        self.assertLess(time.time() - snap["last_ok"], 5)
        self.assertEqual(store.prune({"sw-1"}), 1)
        store.close()


if __name__ == "__main__":
    unittest.main()
