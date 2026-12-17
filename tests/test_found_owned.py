"""A found device whose address belongs to a router of the map (its own or a shared VRRP one) is not drawn a second time."""
import unittest

from switch_overview import topology
from switch_overview.config import AppCfg


class Cfg:
    disabled = set()

    def all_switches(self):
        return [type("S", (), {"id": "sw"})()]


class OwnedTest(unittest.TestCase):
    def test_a_virtual_address_of_a_router_is_that_router(self):
        data = {"nodes": [{"id": "sw", "site_id": "s", "site_name": "S", "external": False},
                          {"id": "rt", "site_id": "s", "site_name": "S", "external": False, "kind": "router"}],
                "links": [], "devices": []}
        rows = {"sw": {"snapshot": {"ports": [{"port": 3, "oper": "up", "lldp": [{"address": "192.0.2.254"}]}]}},
                "rt": {"snapshot": {"interfaces": [{"name": "vlan10", "ips": ["192.0.2.2", "192.0.2.254"]}]}}}
        entry = {"host": "192.0.2.254", "found_name": "vrrp", "model": "", "descr": "", "via": "", "via_port": 0}
        original = topology.neighbors.of
        topology.neighbors.of = lambda port: port.get("lldp") or []
        try:
            topology.add_found(data, Cfg(), rows, [entry])
        finally:
            topology.neighbors.of = original
        self.assertEqual([n["id"] for n in data["nodes"]], ["sw", "rt"])         # no found:… node
        self.assertEqual([(l["a"], l["b"]) for l in data["links"]], [("sw", "rt")])


if __name__ == "__main__":
    unittest.main()
