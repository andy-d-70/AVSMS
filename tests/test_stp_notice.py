"""A link that is up but blocked by spanning tree is a notice: counted in the summary of the site list, nothing else changes."""
import unittest

from switch_overview.store import summarize


def port(n, oper, stp):
    return {"port": n, "oper": oper, "stp": stp, "admin": "up", "untagged": [1], "tagged": []}


class BlockedPortsTest(unittest.TestCase):
    def test_only_a_port_with_link_counts(self):
        data = {"ports": [port(1, "up", "forwarding"), port(2, "up", "blocked"), port(3, "down", "blocked"), port(4, "up", "blocked")]}
        self.assertEqual(summarize(data)["stp_blocked"], 2)

    def test_nothing_is_added_without_blocked_ports(self):
        self.assertNotIn("stp_blocked", summarize({"ports": [port(1, "up", "forwarding")]}))


if __name__ == "__main__":
    unittest.main()
