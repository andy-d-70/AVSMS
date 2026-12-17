"""Vendor and DNS name of an LLDP neighbour, for the port details."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from switch_overview import auth, config, store, web


class FakeDns:
    delay = 0.0

    def __init__(self):
        self.asked = []

    async def resolve(self, name):
        return []

    async def reverse(self, address):
        self.asked.append(address)
        if self.delay:
            await asyncio.sleep(self.delay)
        return "amp.example" if address == "198.51.100.7" else ""


class NeighbourNameTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ht = Path(tmp.name) / "htpasswd"
        auth.set_htpasswd_user(ht, "boss", "correct-horse-battery", rounds=4)
        cfg = config.parse({
            "web": {"allowed_clients": ["192.0.2.0/24"], "secure_cookies": False},
            "database": str(Path(tmp.name) / "o.db"), "auth": {"htpasswd": str(ht), "otp": "off"}, "admins": ["boss"],
            "sites": [{"name": "Hall", "switches": [{"name": "one", "host": "192.0.2.11"}]}],
        })

        async def poll(sw):
            return {"sys": {}, "ports": [
                {"port": 1, "untagged": [], "tagged": [], "neighbors": [{"sys_name": "amp", "address": "198.51.100.7"}]},
                {"port": 2, "untagged": [], "tagged": [], "neighbors": [{"sys_name": "x", "address": "169.254.1.1"}]},
                {"port": 3, "untagged": [], "tagged": [], "neighbors": [{"sys_name": "y", "address": "8.8.8.8"}]}]}

        self.dns = FakeDns()
        self.client = TestClient(web.create_app(cfg, poll_fn=poll, dns=self.dns), headers={"origin": "http://testserver"},
                                 client=("192.0.2.50", 1))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.client.post("/api/login", json={"username": "boss", "password": "correct-horse-battery"})
        self.store = store.Store(cfg.database)
        self.addCleanup(self.store.close)
        self.store.save_ok("one", time.time(), {"sys": {}, "ports": [
            {"port": 1, "untagged": [], "tagged": [], "neighbors": [{"sys_name": "amp", "address": "198.51.100.7"}]},
            {"port": 2, "untagged": [], "tagged": [], "neighbors": [{"sys_name": "x", "address": "169.254.1.1"}]},
            {"port": 3, "untagged": [], "tagged": [], "neighbors": [{"sys_name": "y", "address": "8.8.8.8"}]}]}, 0.1)

    def ports(self):
        return self.client.get("/api/switches/one").json()["data"]["ports"]

    def named(self, wait=3.0):
        """The names are asked for in the background: the next look has them."""
        end = time.monotonic() + wait
        while time.monotonic() < end:
            ports = self.ports()
            if ports[0]["neighbors"][0].get("dns"):
                return ports
            time.sleep(0.05)
        return self.ports()

    def test_name_is_looked_up_once(self):
        self.assertEqual(self.named()[0]["neighbors"][0]["dns"], "amp.example")
        self.assertNotIn("dns", self.ports()[1]["neighbors"][0])
        self.ports()
        self.assertEqual(self.dns.asked, ["198.51.100.7"])

    def test_a_slow_answer_never_holds_the_page_back(self):
        self.dns.delay = 5.0
        begun = time.monotonic()
        self.ports()
        self.assertLess(time.monotonic() - begun, 1.0)

    def test_the_poll_asks_in_advance(self):
        poller = self.client.app.state.writes_poller()
        self.client.portal.call(poller._poll_locked, poller.cfg.switch("one"))        # one poll, no page involved
        end = time.monotonic() + 3
        while time.monotonic() < end and "198.51.100.7" not in self.dns.asked:
            time.sleep(0.05)
        self.assertIn("198.51.100.7", self.dns.asked)       # before any page asked for it
        self.assertEqual(self.dns.asked.count("198.51.100.7"), 1)

    def test_not_asked_when_switched_off(self):
        self.store.settings_set({"opt_client_dns": "off"})
        self.assertNotIn("dns", self.ports()[0]["neighbors"][0])
        self.assertEqual(self.dns.asked, [])


if __name__ == "__main__":
    unittest.main()
