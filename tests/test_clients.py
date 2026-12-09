import time
import unittest

from switch_overview import clients, config, snmp

CFG = {"sites": [
    {"name": "Core", "switches": [{"name": "core", "host": "192.0.2.1"}]},
    {"name": "Hall", "switches": [{"name": "edge", "host": "192.0.2.2"}]},
]}
MAC = "020000000009"


class TableTest(unittest.TestCase):
    def test_mac_table(self):
        ports = [{"ifindex": 5, "port": 1}]
        found = snmp.fdb_entries(
            {"7.2.0.0.0.0.9": 3,            # learned on bridge port 3
             "7.1.0.94.0.0.1": 3,           # multicast
             "7.2.0.0.0.0.10": 40,          # a LAG: no front panel port
             "7.2.0.0.0.0": 3},             # broken index
            {"0.20": 7}, {"3": 5}, ports)
        self.assertEqual(found, [(20, MAC, 1)])

    def test_both_arp_tables(self):
        mac = bytes.fromhex(MAC)
        pairs = snmp.arp_pairs({"3.198.51.100.7": mac, "3.198.51.100.8": b"\0" * 6},
                               {"3.1.4.198.51.100.9": mac, "3.2.16.1.2": mac})
        self.assertEqual(pairs, [(MAC, "198.51.100.7"), (MAC, "198.51.100.9")])


class LocateTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.parse(CFG)
        self.core, self.edge = [s.id for s in self.cfg.all_switches()]
        link = {"port": 48, "neighbors": [{"address": "192.0.2.2"}]}
        self.rows = {self.core: {"snapshot": {"ports": [link]}}, self.edge: {"snapshot": {"ports": []}}}
        now = time.time()
        self.sightings = {MAC: [(self.core, 48, 20, 1, now), (self.edge, 3, 20, 1, now)]}

    def index(self, seen=None):
        return clients.index(self.cfg, seen or self.cfg, self.rows, self.sightings,
                             {MAC: [("198.51.100.7", "amp.example")]})

    def test_the_edge_port_wins_over_the_uplink(self):
        item, = self.index()
        self.assertEqual((item["switch"], item["port"], item["name"], item["uplink"]),
                         (self.edge, 3, "amp.example", False))
        self.assertIn("198.51.100.7", item["words"])

    def test_only_who_sees_that_switch(self):
        only_core = config.parse({"sites": CFG["sites"][:1]})
        self.assertEqual(self.index(only_core), [])        # not shown on the uplink instead

    def test_the_neighbour_switch_is_not_one_of_its_devices(self):
        link = {"port": 48, "neighbors": [{"address": "192.0.2.2", "chassis": "02:00:5e:10:20:00", "port_id": "02:00:5e:10:20:26"}]}
        self.rows[self.core]["snapshot"]["ports"] = [link]
        now = time.time()
        self.sightings = {"02005e102026": [(self.core, 48, 1, 1, now)],       # its own port address
                          "02005e102112": [(self.core, 48, 1, 1, now)],       # another of its addresses, close to the base
                          "02005effffff": [(self.core, 48, 1, 1, now)],       # same maker, far away: a device
                          "02005f000001": [(self.core, 48, 200, 1, now)]}     # another maker: a device
        found = clients.index(self.cfg, self.cfg, self.rows, self.sightings, {})
        self.assertEqual(sorted(i["mac"] for i in found), ["02005effffff", "02005f000001"])

    def test_a_hidden_vlan_is_not_named(self):
        limited = config.parse(CFG)
        limited._vlans = frozenset({1})
        item, = clients.index(self.cfg, limited, self.rows, self.sightings, {})
        self.assertIsNone(item["vlan"])


if __name__ == "__main__":
    unittest.main()
