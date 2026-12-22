"""Search index (no network)."""
import unittest

from switch_overview import config, find

CFG = config.parse({"sites": [{"name": "A", "switches": [{"name": "one", "host": "192.0.2.1"},
                                                          {"name": "two", "host": "192.0.2.2"}]}]})


class FindTest(unittest.TestCase):
    def test_index(self):
        rows = {"one": {"snapshot": {"model": "M4250", "sys": {"name": "core"}, "ports": [
            {"port": 1, "alias": "", "lldp": {"sys_name": "Desk", "address": "192.0.2.50", "port_id": "eth0"}},
            {"port": 2, "alias": "Stage box"}, {"port": 3, "alias": ""}]}}}
        items = find.index(CFG, rows)
        self.assertEqual([(i["switch"], i["port"], i["name"]) for i in items],
                         [("one", None, "one"), ("one", 1, "Desk"), ("one", 2, "Stage box"), ("two", None, "two")])
        self.assertEqual(items[1]["words"], ["192.0.2.50", "eth0"])
        self.assertNotIn("community", str(items))

    def test_a_neighbouring_switch_of_ours_is_a_port_of_that_switch(self):
        rows = {"one": {"snapshot": {"ports": [{"port": 9, "lldp": {"sys_name": "two", "address": "192.0.2.2", "port_id": "0/1"}}]}}}
        items = find.index(CFG, rows)
        self.assertEqual([i.get("of") for i in items], [None, "two", None])


if __name__ == "__main__":
    unittest.main()
