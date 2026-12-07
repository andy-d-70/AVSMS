"""RSTP priority, hardware health and SFP optics as NETGEAR reports them; made-up values."""
import unittest

from switch_overview import config, snmp, topology


class HealthTest(unittest.TestCase):
    def tables(self, **changed):
        w = {snmp.FAN_STATE: {"1.0": 2, "1.1": 2}, snmp.FAN_RPM: {"1.0": b"4500", "1.1": b"4400"},
             snmp.PSU_STATE: {"1.0": 11, "1.1": 2}, snmp.TEMP_STATE: {"1.0": 1, "1.1": 1},
             snmp.TEMP_C: {"1.0": 23, "1.1": 38}}
        w.update(changed)
        return w

    def test_standby_is_healthy(self):
        found = snmp.health(self.tables())
        self.assertEqual((found["temp"], found["psus"], found["problems"]), (38, ["standby", "ok"], []))
        self.assertEqual(found["fans"][0], {"state": "ok", "rpm": "4500"})

    def test_fan_code_10_is_no_problem(self):
        found = snmp.health({snmp.FAN_STATE: {"1.0": 10}})
        self.assertEqual((found["fans"][0]["state"], found["problems"]), ("normal (code 10)", []))

    def test_unknown_codes_are_problems(self):
        found = snmp.health(self.tables(**{snmp.FAN_STATE: {"1.0": 3, "1.1": 2}, snmp.TEMP_STATE: {"1.0": 1, "1.1": 3}}))
        self.assertEqual(found["problems"], ["Fan 1: failed", "Temperature sensor 2: critical"])

    def test_nothing_reported(self):
        self.assertIsNone(snmp.health({}))
        self.assertIsNone(snmp.bridge({}))
        self.assertEqual(snmp.optics({}), {})

    def test_optics(self):
        found = snmp.optics({snmp.SFP_TEMP: {"6": 315}, snmp.SFP_RX: {"6": -40000}, snmp.SFP_TX: {"6": -2876},
                             snmp.SFP_LOS: {"6": 1}, snmp.SFP_FAULT: {"6": b"Local Fault"}})
        self.assertEqual(found[6], {"temp": 31.5, "tx": -2.876, "rx": None, "los": True, "fault": "Local Fault"})

    def test_bridge(self):
        own, root = bytes.fromhex("2000020000000001"), bytes.fromhex("0000020000000002")
        self.assertEqual(snmp.bridge({"2.0": 8192, "3.0": own, "4.0": root}), {"priority": 8192, "root": False})
        self.assertEqual(snmp.bridge({"2.0": 0, "3.0": root, "4.0": root}), {"priority": 0, "root": True})

    def test_map_gets_priority_and_problems(self):
        cfg = config.parse({"sites": [{"name": "A", "switches": [{"name": "one", "host": "192.0.2.1"}]}]})
        rows = {"one": {"snapshot": {"ports": [], "rstp": {"priority": 0}, "health": {"problems": ["Fan 1"]}}}}
        node, = topology.build(cfg, rows)["nodes"]
        self.assertEqual((node["priority"], node["problems"], node["also"]), (0, ["Fan 1"], []))


if __name__ == "__main__":
    unittest.main()
