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


if __name__ == "__main__":
    unittest.main()
