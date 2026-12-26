import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from starlette.testclient import TestClient

from switch_overview import auth, baseline, config, devicetypes, snmp, topology, stpfix, store, web

PASSWORD = "correct-horse-battery"
ORIGIN = {"Origin": "https://testserver"}


class StpFixTest(unittest.TestCase):
    def setUp(self):
        self.sent, self.values, self.refuse, self.lost = [], {}, False, False
        self.silent, self.spare = 0, "down"

        def port(number, neighbor=None, **stpx):
            return {"port": number, "ifindex": number, "oper": "up", "admin": "up", "stp": "forwarding",
                    "neighbors": [{"sys_name": neighbor}] if neighbor else [],
                    "stpx": {"edge": False, "admin_edge": False, "root_guard": False, "tcn_guard": True, **stpx}}

        async def poll(sw):
            if self.silent:
                self.silent -= 1
                raise ConnectionError("no answer")
            if sw.name == "two":
                return {"sys": {"name": "two"}, "rstp": {"priority": 32768, "root": False}, "ports": [port(1, "one")]}
            return {"sys": {"name": "one"}, "rstp": {"priority": 32768, "root": False},
                    "ports": [port(1, "two"), port(2), {**port(3), "oper": self.spare}]}

        async def send(sw, creds, steps):
            if self.refuse:
                return ["port: refused"]
            self.sent += steps
            for _, binds in steps:
                self.values.update({o: v[1] if isinstance(v, tuple) else v for o, v in binds})
            return []

        async def read_back(sw, creds, oids):
            if self.lost:
                raise ConnectionError("no answer")
            return [self.values[o] for o in oids]

        for target, name, fn in ((baseline, "send", send), (baseline, "read_back", read_back), (stpfix, "SETTLE_S", 0), (stpfix, "REREAD_WAIT_S", 0)):
            patcher = mock.patch.object(target, name, fn)
            patcher.start()
            self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ht = Path(tmp.name) / "htpasswd"
        for name in ("boss", "viewer"):
            auth.set_htpasswd_user(ht, name, PASSWORD, rounds=4)
        self.cfg = config.parse({
            "web": {"allowed_clients": ["192.0.2.0/24"], "secure_cookies": False},
            "database": str(Path(tmp.name) / "o.db"),
            "auth": {"htpasswd": str(ht), "otp": "off"}, "admins": ["boss"],
            "sites": [{"name": "Hall", "switches": [{"name": "one", "host": "192.0.2.11"}, {"name": "two", "host": "192.0.2.12"}]}]})
        app = web.create_app(self.cfg, poll_fn=poll, poe_fn=poll, led_fn=poll)
        self.admin = self.client(app, "boss", start=True)
        self.viewer = self.client(app, "viewer")
        self.sid = self.cfg.all_switches()[0].id
        self.store = store.Store(self.cfg.database)
        self.addCleanup(self.store.close)
        for sw in self.cfg.all_switches():
            self.store.save_ok(sw.id, time.time(), __import__("asyncio").run(poll(sw)), 0.1)

    def client(self, app, name, start=False):
        c = TestClient(app, headers=ORIGIN, client=("192.0.2.50", 1))
        if start:
            c.__enter__()
            self.addCleanup(c.__exit__, None, None, None)
        self.assertEqual(c.post("/api/login", json={"username": name, "password": PASSWORD}).status_code, 200)
        return c

    def fix(self, code=200, who=None, **more):
        r = (who or self.admin).post("/api/stp/fix", json={"switch_id": self.sid, **more})
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def allow(self):
        r = self.admin.post("/api/writes", json={"user": "writer", "auth_key": "authentication-1",
                                                 "priv_key": "privacy-pass-1", "own_password": PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.admin.post("/api/writes/switch", json={"switch_id": self.sid, "enabled": True, "own_password": PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.admin.post("/api/baseline/allow", json={"switch_id": self.sid, "allowed": True})
        self.assertEqual(r.status_code, 200, r.text)

    def one(self):
        return next(s for s in self.admin.get("/api/stp/switches").json()["switches"] if s["id"] == self.sid)

    def test_only_client_ports_of_an_allowed_switch(self):
        self.assertEqual(self.viewer.get("/api/stp/switches").status_code, 403)
        self.assertEqual(self.admin.get("/api/stp/profile").json()["checked"], [], "the baseline starts empty")
        self.assertEqual(self.viewer.post("/api/stp/profile", json={"checked": []}).status_code, 403)
        self.assertEqual(self.admin.post("/api/stp/profile", json={"checked": ["root_guard"]}).status_code, 200)
        every = self.admin.get("/api/stp/switches").json()["switches"]
        self.assertEqual(sorted(s["name"] for s in every), ["one", "two"], "the search finds every switch")
        ports = {p["port"]: p for p in self.one()["ports"]}
        self.assertEqual(ports[2]["fix"], ["edge", "root"])
        self.assertEqual((ports[1]["uplink"], ports[1]["fix"]), (True, []), "a link is shown and never written")
        self.assertEqual(self.admin.post("/api/stp/refresh", json={"switch_id": self.sid}).status_code, 200)
        self.assertEqual(self.viewer.post("/api/stp/refresh", json={"switch_id": self.sid}).status_code, 403)
        self.fix(403, self.viewer)
        self.fix(403)                                   # not allowed yet
        self.assertEqual(self.sent, [])
        self.allow()
        got = self.fix(ports=[1, 2])                    # the uplink is asked for and still left alone
        self.assertEqual((got["written"], got["failed"]), (1, ""))
        self.assertEqual([o for _, binds in self.sent for o, _ in binds], [f"{snmp.STP_ADMIN_EDGE}.2", f"{snmp.STP_ROOT_GUARD}.2"])
        text = "\n".join(self.admin.get("/api/baseline/log", params={"switch_id": self.sid}).json()["lines"])
        for part in ("write port 2", "read [", "says what was written", "summary:", "nothing was saved"):
            self.assertIn(part, text)
        self.assertNotIn("privacy-pass-1", text)

    def test_priority_first_and_the_first_failure_stops(self):
        self.allow()
        want = self.one()["priority"]
        got = self.fix(priority=True)
        if want:
            self.assertEqual(self.sent[0][1], [(stpfix.CST_PRIORITY, ("unsigned", want["want"]))])
        self.sent.clear()
        self.lost = True                                # the switch stops answering after the first write
        got = self.fix()
        self.assertIn("no answer after writing", got["failed"])
        self.assertEqual((len(self.sent), got["written"]), (1, 0))
        self.lost, self.refuse = False, True
        self.assertIn("refused", self.fix()["failed"])

    def ack(self, code=200, who=None, **body):
        r = (who or self.admin).post("/api/stp/ack", json={"switch_id": self.sid, **body})
        self.assertEqual(r.status_code, code, r.text)

    def port(self, number):
        return next(p for p in self.one()["ports"] if p["port"] == number)

    def test_a_spare_is_acknowledged_until_it_gets_a_link_or_is_taken_back(self):
        self.admin.post("/api/stp/profile", json={"checked": ["root_guard", "unused_shut"]})
        self.ack(403, self.viewer, ports=[3], reason="spare")
        self.ack(400, ports=[3], reason=" ")
        self.ack(400, ports=[2], reason="spare")                    # it has a link
        self.ack(ports=[2, 3], reason="spare")
        self.assertEqual((self.port(3)["ack"]["reason"], self.port(2)["ack"]), ("spare", None))
        self.ack(ports=[3], ack=False)
        self.assertIsNone(self.port(3)["ack"])
        self.ack(ports=[3], reason="spare")
        self.allow()
        self.fix()                                                  # "all" leaves an acknowledged port alone
        self.assertFalse([o for _, binds in self.sent for o, _ in binds if o.endswith(".3")])
        self.spare = "up"
        self.assertEqual(self.admin.post("/api/stp/refresh", json={"switch_id": self.sid}).status_code, 200)
        self.spare = "down"                                         # gone again: the acknowledgement stays ended
        self.admin.post("/api/stp/refresh", json={"switch_id": self.sid})
        self.assertIsNone(self.port(3)["ack"])

    def test_where_a_router_hangs(self):
        rows = {"gate": {"snapshot": {"interfaces": [{"name": "ether1"}, {"name": "ether2"}]}},
                self.sid: {"snapshot": {"ports": [{"port": 1, "oper": "up", "neighbors": [{"address": "192.0.2.1", "port_id": "bridge/ether1"}]},
                                                  {"port": 5, "oper": "down"}]}}}
        cfg = config.parse({"sites": [{"name": "Hall", "switches": [{"name": "one", "host": "192.0.2.11"}],
                                       "routers": [{"name": "gate", "host": "192.0.2.1"}]}]})
        got = topology.router_uplinks(cfg, rows, [{"id": 3, "router_id": "gate", "router_port": "ether2", "switch_id": "one", "switch_port": 5}], "gate")
        self.assertEqual([(u["interface"], u["port"], u["declared"], u["up"]) for u in got], [("ether1", 1, None, True), ("ether2", 5, 3, False)])
        self.assertEqual(self.viewer.get("/api/routers/gate/uplinks").status_code, 403)
        self.assertEqual(self.admin.get(f"/api/routers/{self.sid}/uplinks").status_code, 404)

    def test_device_types(self):
        mac = "02:00:00:00:00:21"
        self.store.clients_save(self.sid, {"macs": [(1, mac.replace(":", ""), 2)]}, time.time())
        post = lambda who=None, **body: (who or self.admin).post("/api/device-types", json={"macs": [mac], **body})
        self.assertEqual(post(self.viewer, type="AP").status_code, 403)
        self.assertEqual(post(type="toaster").status_code, 422)
        self.assertEqual(post(type="AP").status_code, 200)
        self.assertEqual((self.port(2)["types"], self.port(2)["uplink"]), (["AP"], False))
        self.assertEqual(post(type="switch").status_code, 200)
        self.assertEqual((self.port(2)["types"], self.port(2)["uplink"], self.port(2)["fix"]), (["switch"], True, []))
        self.assertEqual(post(type="").status_code, 200)
        self.assertEqual(self.port(2)["types"], [])

    def test_an_access_point_that_says_it_is_a_switch(self):
        self.assertEqual(devicetypes.bridges({"a": {"snapshot": {"ports": [{"neighbors": [{"chassis": "02:00:00:00:00:21", "bridge": True}]}]}}},
                                             {"020000000021", "020000000022"}), ["020000000021"])
        w = {c: {} for c in snmp.COLUMNS}
        for n, caps in ((1, bytes([0x28])), (2, bytes([0x30])), (3, bytes([0x24]))):      # switch+router, AP, phone
            w[snmp.LLDP_REM_SYS_NAME][f"0.{n}.1"] = b"x"
            w[snmp.LLDP_REM_CAPS][f"0.{n}.1"] = caps
        self.assertEqual([bool(snmp.lldp_neighbors(w)[n][0].get("bridge")) for n in (1, 2, 3)], [True, False, False])

    def test_a_slow_switch_is_asked_again_and_silence_is_called_unconfirmed(self):
        self.allow()
        self.silent = 1
        got = self.fix(ports=[2])
        self.assertEqual((got["written"], got["failed"], got["unconfirmed"]), (1, "", False))
        self.silent = 99
        got = self.fix(ports=[2])
        self.assertTrue(got["unconfirmed"])
        text = "\n".join(self.admin.get("/api/baseline/log", params={"switch_id": self.sid}).json()["lines"])
        self.assertIn("UNCONFIRMED", text)
        self.assertNotIn("nothing left open", text.split("summary:")[-1])


if __name__ == "__main__":
    unittest.main()
