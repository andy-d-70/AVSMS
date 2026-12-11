"""What a port of a VLAN trace is called (python -m unittest -v)."""
import unittest

from switch_overview import vlans


class NameTest(unittest.TestCase):
    def test_a_device_without_a_readable_name_shows_its_address(self):
        mac = "001122334455"
        self.assertEqual(vlans._device_label({"name": "00:11:22:33:44:55", "mac": mac, "ips": []}), "00:11:22:33:44:55")
        self.assertEqual(vlans._device_label({"name": "00:11:22:33:44:55", "mac": mac, "ips": ["192.0.2.7"]}), "192.0.2.7")
        self.assertEqual(vlans._device_label({"name": "desk-1", "mac": mac, "ips": []}), "desk-1")

    def test_a_neighbor_without_a_name(self):
        port = {"port": 1, "neighbors": [{"sys_name": "", "chassis": "00:11:22:33:44:55", "port_id": "1"}]}
        self.assertEqual(vlans._neighbor(port), "00:11:22:33:44:55")
        out = vlans._port(port, "tagged", "", [])
        self.assertEqual(out["neighbor"], "00:11:22:33:44:55")
        self.assertIsInstance(out["vendor"], str)
        self.assertEqual(vlans._port({"port": 2}, "tagged", "", [])["vendor"], "")


if __name__ == "__main__":
    unittest.main()
