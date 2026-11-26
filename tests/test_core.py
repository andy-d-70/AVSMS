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

    def test_parse_ports(self):
        self.assertEqual(config.parse_ports("1-3, 7"), (1, 2, 3, 7))


class SnmpParseTest(unittest.TestCase):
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
