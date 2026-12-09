"""VLAN list and tracer (no network)."""
import unittest

from switch_overview import config, vlans

CFG = config.parse({"sites": [
    {"name": "A", "switches": [{"name": "one", "host": "192.0.2.1"}, {"name": "two", "host": "192.0.2.2"}]},
    {"name": "B", "switches": [{"name": "three", "host": "192.0.2.3"}]}]})


def port(n, untagged=(), tagged=(), **extra):
    return {"port": n, "oper": "up", "untagged": list(untagged), "tagged": list(tagged), **extra}


ROWS = {
    "one": {"snapshot": {"vlans": {"1": "default", "42": "Audio", "7": "Idle"},
                         "ports": [port(2, tagged=[42]), port(1, [42], alias="mic", lldp={"sys_name": "Desk"})]}},
    "two": {"snapshot": {"vlans": {"42": "Sound"}, "ports": [port(1, [1])]}},
}


class VlanTest(unittest.TestCase):
    def test_overview(self):
        data = vlans.overview(CFG, ROWS)
        found = {v["id"]: v for v in data["vlans"]}
        self.assertEqual(sorted(found), [1, 7, 42])
        self.assertEqual(found[42]["sites"], {"a": {"switches": 1, "ports": 2, "defined": 1}})
        self.assertEqual(found[7]["sites"]["a"], {"switches": 0, "ports": 0, "defined": 1})
        self.assertEqual(sorted([found[42]["name"], *found[42]["other_names"]]), ["Audio", "Sound"])
        self.assertEqual([s["nodata"] for s in data["sites"]], [0, 1])

    def test_trace(self):
        data = vlans.trace(CFG, ROWS, 42)
        one, two = data["sites"][0]["switches"]
        self.assertEqual([(p["port"], p["how"]) for p in one["ports"]], [(1, "untagged"), (2, "tagged")])
        self.assertEqual((one["ports"][0]["alias"], one["ports"][0]["neighbor"]), ("mic", "Desk"))
        self.assertEqual((one["state"], two["state"], data["sites"][1]["switches"][0]["state"]),
                         ("ports", "defined", "nodata"))
        self.assertEqual(vlans.trace(CFG, ROWS, 99)["sites"][0]["switches"][0]["state"], "absent")
        self.assertNotIn("community", str(data))

    def test_what_the_filters_need(self):
        rows = {"one": {"snapshot": {"vlans": {"42": "Audio"}, "ports": [
            port(1, [42], poe="delivering", alias="amp"), port(2, [42], oper="down"), port(3, [42], oper="down", lldp={"sys_name": "X"}),
            port(4, [42], tagged=[5, 6])]}}}
        devices = {("one", 1): [{"name": "amp.example", "vendor": "Acme", "mac": "02:00:00:00:00:09", "ips": ["192.0.2.9"]},
                                {"name": "second", "vendor": "", "mac": "02:00:00:00:00:0a", "ips": []}]}
        one = vlans.trace(CFG, rows, 42, devices)["sites"][0]["switches"][0]["ports"]
        first, free, linked, trunk = one
        self.assertEqual((first["poe"], first["clients"], first["device"], first["empty"]), ("delivering", 2, "amp.example +1", False))
        self.assertIn("Acme", first["device_words"])
        self.assertIn("192.0.2.9", first["device_words"])
        self.assertEqual((free["empty"], free["clients"], free["device"], free["poe"], free["has_neighbor"]), (True, 0, "", "", False))
        self.assertEqual((linked["empty"], linked["has_neighbor"]), (False, True))      # no link, but a neighbour is known
        self.assertEqual((trunk["vlans"], trunk["trunk"]), (3, True))                   # a count of VLANs on the port

    def test_devices_by_port_leave_out_what_was_only_learned_over_a_link(self):
        from switch_overview import clients
        items = [{"switch": "one", "port": 1, "uplink": False}, {"switch": "one", "port": 48, "uplink": True}]
        self.assertEqual(list(clients.by_port(items)), [("one", 1)])


if __name__ == "__main__":
    unittest.main()
