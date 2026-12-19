import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from switch_overview import auth, config, patching, store, vlanfix, web


class Dev:
    def __init__(self, egress, untagged):
        self.t = {patching.EGRESS: egress, patching.UNTAGGED: untagged}
        self.sent = []

    async def walk(self, base):
        return {str(k): v for k, v in self.t[base].items()}

    async def set(self, values):
        self.sent += values
        for oid, value in values:
            base, _, vlan = oid.rpartition(".")
            self.t[base][int(vlan)] = value


class VlanFixTest(unittest.TestCase):
    def test_a_tagged_member_is_added_and_nothing_else(self):
        dev = Dev({1: b"\x80", 20: b"\x40"}, {1: b"\x80", 20: b"\x00"})
        asyncio.run(vlanfix.add_tagged(dev, 1, 20))
        self.assertEqual(dev.sent, [(f"{patching.EGRESS}.20", b"\xc0")])
        with self.assertRaises(ConnectionError):
            asyncio.run(vlanfix.add_tagged(dev, 1, 30))

    def test_what_is_added_and_what_is_only_said(self):
        cfg = config.parse({"sites": [{"name": "Hall", "switches": [{"name": "one", "host": "192.0.2.11"},
                                                                     {"name": "two", "host": "192.0.2.12"}]}]})
        a, b = [s.id for s in cfg.all_switches()]

        def row(name, other, tagged, untagged, vlans):
            return {"snapshot": {"sys": {"name": name}, "vlans": {str(v): {} for v in vlans}, "ports": [
                {"port": 1, "oper": "up", "speed": 1000, "untagged": untagged, "tagged": tagged, "neighbors": [{"sys_name": other}]}]}}

        rows = {a: row("one", "two", [20, 30], [1], [1, 20, 30]), b: row("two", "one", [], [1, 40], [1, 20, 40])}
        link = vlanfix.links(cfg, rows)[0]
        add = {x["vlan"]: (x["switch_id"], x["why_not"] == "") for x in link["add"]}
        self.assertEqual(add, {20: (b, True), 30: (b, False)})            # 30 is not on the second switch
        self.assertEqual([v["vlan"] for v in link["advice"]], [40], "untagged differences are only said")


class FixPageTest(unittest.TestCase):
    def test_only_a_general_port_of_an_allowed_switch_is_written(self):
        password, mode = "correct-horse-battery", [2]
        dev = Dev({1: b"\x80", 20: b"\x00"}, {1: b"\x80", 20: b"\x00"})

        async def get(oids):
            return [mode[0]]
        dev.get = get

        async def on_device(sw, creds, work):
            return await work(dev)

        async def poll(sw):
            tagged = [20] if sw.name == "one" or patching.has(dev.t[patching.EGRESS][20], 1) else []
            return {"sys": {"name": sw.name}, "vlans": {"1": {}, "20": {}}, "ports": [
                {"port": 1, "ifindex": 1, "oper": "up", "speed": 1000, "untagged": [1], "tagged": tagged,
                 "neighbors": [{"sys_name": "two" if sw.name == "one" else "one"}]}]}

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ht = Path(tmp.name) / "htpasswd"
        auth.set_htpasswd_user(ht, "boss", password, rounds=4)
        cfg = config.parse({"web": {"allowed_clients": ["192.0.2.0/24"], "secure_cookies": False},
                            "database": str(Path(tmp.name) / "o.db"), "auth": {"htpasswd": str(ht), "otp": "off"}, "admins": ["boss"],
                            "sites": [{"name": "Hall", "switches": [{"name": "one", "host": "192.0.2.11"},
                                                                    {"name": "two", "host": "192.0.2.12"}]}]})
        app = web.create_app(cfg, poll_fn=poll, poe_fn=poll, led_fn=poll, patch_fn=on_device)
        c = TestClient(app, headers={"Origin": "https://testserver"}, client=("192.0.2.50", 1))
        c.__enter__()
        self.addCleanup(c.__exit__, None, None, None)
        self.assertEqual(c.post("/api/login", json={"username": "boss", "password": password}).status_code, 200)
        other = cfg.all_switches()[1]
        db = store.Store(cfg.database)
        self.addCleanup(db.close)
        for sw in cfg.all_switches():
            db.save_ok(sw.id, time.time(), asyncio.run(poll(sw)), 0.1)
        body = {"switch_id": other.id, "port": 1, "vlans": [20]}
        self.assertEqual(c.post("/api/vlan-links/fix", json=body).status_code, 403)         # no write access
        for path, data in (("/api/writes", {"user": "writer", "auth_key": "authentication-1", "priv_key": "privacy-pass-1", "own_password": password}),
                           ("/api/writes/switch", {"switch_id": other.id, "enabled": True, "own_password": password}),
                           ("/api/baseline/allow", {"switch_id": other.id, "allowed": True})):
            self.assertEqual(c.post(path, json=data).status_code, 200, path)
        got = c.post("/api/vlan-links/fix", json=body).json()
        self.assertIn("general mode", got["failed"])
        self.assertEqual(dev.sent, [])
        mode[0] = 3
        got = c.post("/api/vlan-links/fix", json=body).json()
        self.assertEqual((got["done"], got["failed"], got["left"]), ([20], "", []), got)


if __name__ == "__main__":
    unittest.main()
