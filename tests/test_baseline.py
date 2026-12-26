"""Switch baseline: what is checked, what is listed, and what may be written."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from starlette.testclient import TestClient

from switch_overview import auth, baseline, config, store, web

PASSWORD = "correct-horse-battery"
ORIGIN = {"origin": "http://testserver"}
F = baseline.FIELDS


def answers(**more):
    """What a switch with everything says."""
    scalars = {baseline.SYSLOG_ON: 2, F["location"]["oid"]: b"Hall", F["gateway"]["oid"]: bytes([192, 0, 2, 1]),
               F["ssh"]["oid"]: 2, F["telnet"]["oid"]: 1, baseline.SSH_KEYS: 8, **more}
    tables = {t: {} for t in baseline.TABLES}
    tables[baseline.LOG_HOST + "2"] = {"1": 1}
    tables[baseline.LOG_HOST + "3"] = {"1": b"192.0.2.99"}
    tables[baseline.LOG_HOST + "4"] = {"1": 514}
    tables[baseline.DNS_STATUS] = {"1.4.53.2.0.192": 1}
    return scalars, tables


class RulesTest(unittest.TestCase):
    def test_the_time_zone_name_is_shown_only(self):
        self.assertEqual(baseline.clean({"tz_name": "CET", "tz_hours": "1"}), {"tz_hours": "1"})
        rows = {r["item"]: r for r in baseline.compare({"tz_hours": "1", "tz_name": "CET"}, {"tz_hours": "1", "tz_name": "ZZZZ"}, {})}
        self.assertEqual((rows["tz_name"]["state"], rows["tz_name"]["fix"], rows["tz_name"]["have"]), ("shown", False, "ZZZZ"))
        self.assertEqual([r["item"] for r in baseline.compare({"location": "x"}, {"location": "x", "tz_name": "ZZZZ"}, {})], ["location"])

    def test_what_is_typed(self):
        got = baseline.clean({"syslog_hosts": ["192.0.2.5", "Log.Example.org:1514 TLS", " "], "tz_hours": "01", "location": " ",
                              "ssh": "on"})
        self.assertEqual(got, {"syslog_hosts": ["192.0.2.5:514 udp", "log.example.org:1514 tls"], "tz_hours": "1", "ssh": "on"})
        self.assertEqual(baseline.clean({"netmask": "255.255.254.0", "domain": "av.example.org"}),
                         {"netmask": "255.255.254.0", "domain": "av.example.org"})
        for bad in ({"netmask": "192.0.2.1"}, {"domain": "two words"}, {"ntp": ["a..b"]}, {"tz_hours": "20"}, {"ssh": "yes"}, {"dns": ["name.example"]}, {"ntp": ["999.1.1.1"]}, {"x": "1"},
                    {"location": "Büro"}, {"syslog_hosts": ["a:70000"]},
                    {"syslog_hosts": ["192.0.2.5:514 tcp"]}):
            with self.assertRaises(ValueError, msg=str(bad)):
                baseline.clean(bad)

    def test_the_site_wins(self):
        base = {"global": {"location": "a", "ssh": "on"}, "sites": {"s": {"location": "b"}, "s/x": {"location": "c"}}}
        self.assertEqual(baseline.wanted(base, ["s", "s/x"]), {"location": "c", "ssh": "on"})
        self.assertEqual(baseline.wanted(base, ["other"]), {"location": "a", "ssh": "on"})

    def test_named_baselines(self):
        old = {"global": {"location": "a"}, "sites": {"s": {"ssh": "on"}}}
        self.assertEqual(baseline.wanted(old, ["s"], "one"), {"location": "a", "ssh": "on"})
        base = baseline.normal(old)
        base["profiles"]["Stage"] = {"location": "b"}
        base["assign"] = {"site:s": "Stage", "switch:two": "Default", "switch:three": "gone"}
        self.assertEqual(baseline.wanted(base, ["s"], "one"), {"location": "b", "ssh": "on"})
        self.assertEqual(baseline.wanted(base, ["s"], "two"), {"location": "a", "ssh": "on"})
        self.assertEqual(baseline.used(base, ["s"], "three"), "Stage")
        self.assertEqual(baseline.used(base, ["other"]), "Default")

    def test_compare(self):
        found = baseline.decode(*answers())
        self.assertEqual((found["syslog_hosts"], found["dns"], found["gateway"], found["ecdsa_key"], found["dsa_key"]),
                         (["192.0.2.99:514 udp"], ["192.0.2.53"], "192.0.2.1", "yes", "no"))
        want = {"syslog_hosts": ["192.0.2.5:514 udp"], "dns": [], "ssh": "on", "domain": "example.org", "gateway": "192.0.2.254",
                "location": "Hall", "dsa_key": "no"}
        rows = {r["item"]: r for r in baseline.compare(want, found, {})}
        self.assertEqual({k: r["state"] for k, r in rows.items()},
                         {"syslog_hosts": "differs", "dns": "extra", "ssh": "differs", "domain": "unreadable",
                          "gateway": "differs", "location": "ok", "dsa_key": "ok"})
        self.assertFalse(rows["gateway"]["fix"], "the management gateway is never written")
        note = {"ssh": {"have": "off", "comment": "lab", "by": "boss"}}
        self.assertEqual(baseline.compare({"ssh": "on"}, found, note)[0]["state"], "accepted")
        self.assertEqual(baseline.compare({"ssh": "on"}, found, {"ssh": {"have": "on"}})[0]["state"], "differs")

    def test_the_management_address_on_a_vlan_interface(self):
        zero, b = bytes(4), baseline
        scalars = {F["netmask"]["oid"]: zero, F["gateway"]["oid"]: zero, F["mgmt_vlan"]["oid"]: 1, F["addressing"]["oid"]: 1,
                   b.GATEWAYS[3]: bytes([192, 0, 2, 1]), "polled": "192.0.2.11", b.SYSLOG_ON: 1}
        tables = {b.IP_IF: {"192.0.2.11": 55}, b.IP_MASK: {"192.0.2.11": bytes([255, 255, 255, 0])}, b.VLAN_IF: {"20": 55}}
        found = b.decode(scalars, tables)
        self.assertEqual({k: found.get(k) for k in b.MANAGEMENT},
                         {"netmask": "255.255.255.0", "gateway": "192.0.2.1", "mgmt_vlan": "20", "addressing": None})
        nothing = b.decode({F["netmask"]["oid"]: zero, F["gateway"]["oid"]: zero, b.SYSLOG_ON: 1}, {})
        self.assertEqual([k for k in b.MANAGEMENT if k in nothing], [], "0.0.0.0 is not a value")

    def test_the_routing_interface_table(self):
        b = baseline
        scalars = {F["netmask"]["oid"]: bytes(4), "polled": "192.0.2.11", b.SYSLOG_ON: 1, b.PORT_MASK: bytes([255, 0, 0, 0])}
        tables = {b.VLAN_IF: {"1": 26}, b.RIF_IP: {"26": bytes([192, 0, 2, 11]), "27": bytes([198, 51, 100, 1])},
                  b.RIF_MASK: {"26": bytes([255, 255, 254, 0])}, b.RIF_METHOD: {"26": 1}}
        found = b.decode(scalars, tables)
        self.assertEqual({k: found.get(k) for k in ("netmask", "mgmt_vlan", "addressing")},
                         {"netmask": "255.255.254.0", "mgmt_vlan": "1", "addressing": "static"})
        tables[b.RIF_METHOD]["26"] = 2
        self.assertEqual(b.decode(scalars, tables)["addressing"], "DHCP")

    def test_without_address_tables_and_classic_fields(self):
        zero, b = bytes(4), baseline
        scalars = {F["netmask"]["oid"]: zero, F["mgmt_vlan"]["oid"]: 1, b.PORT_MASK: bytes([255, 255, 255, 0]),
                   b.GATEWAYS[1]: bytes([192, 0, 2, 1]), b.GATEWAYS[2]: zero, "polled": "198.51.100.11", b.SYSLOG_ON: 1}
        found = b.decode(scalars, {b.VLAN_IF: {"1": 26}})
        self.assertEqual((found.get("mgmt_vlan"), found.get("netmask")), ("1", None), "the service port's mask is not borrowed")
        self.assertIsNone(b.decode(scalars, {b.VLAN_IF: {"20": 26}}).get("mgmt_vlan"), "no routing interface to agree with")
        in_use = {**scalars, b.GATEWAYS[2]: bytes([192, 0, 2, 1])}
        self.assertEqual(b.decode(in_use, {}).get("netmask"), "255.255.255.0")

    def test_other_syslog_hosts_stay_and_the_app_is_added(self):
        values = {baseline.RECEIVER: '{"enabled": true, "address": "192.0.2.7", "port": 5514}'}
        want = baseline.expected({"global": {"ssh": "on"}}, [], values)
        self.assertEqual(want["syslog_hosts"], ["192.0.2.7:5514 udp"])
        scalars, tables = answers()
        rows = baseline.compare(want, baseline.decode(scalars, tables), {})
        steps = baseline.plan(rows, ["syslog_hosts"], True, tables, scalars)
        self.assertEqual([w.split(":")[0] for w, _ in steps], ["add Syslog servers"], "the other host is not removed")
        self.assertEqual(baseline.expected({}, [], {}), {})

    def test_the_syslog_transport(self):
        scalars, tables = answers()
        rows = baseline.compare({"syslog_hosts": ["192.0.2.99:514 tls"]}, baseline.decode(scalars, tables), {})
        steps = baseline.plan(rows, ["syslog_hosts"], False, tables, scalars)
        self.assertEqual(steps[0][1], [(baseline.LOG_HOST + "7.1", 6)], "the same server over UDP goes first")
        self.assertIn((baseline.LOG_HOST + "8.1", 1), steps[1][1])

    def test_a_switch_without_vendor_objects_has_no_lists(self):
        self.assertNotIn("ntp", baseline.decode({F["location"]["oid"]: b"x", baseline.SYSLOG_ON: None}, {}))

    def test_what_is_written(self):
        scalars, tables = answers()
        found = baseline.decode(scalars, tables)
        want = {"syslog_hosts": ["192.0.2.5:1514 udp"], "dns": ["192.0.2.54"], "ssh": "on", "gateway": "192.0.2.254"}
        rows = baseline.compare(want, found, {})
        steps = baseline.plan(rows, list(want), False, tables, scalars)
        written = [o for _, binds in steps for o, _ in binds]
        self.assertEqual(len(steps), 2)
        self.assertFalse([o for o in written if o.startswith(baseline.DNS_STATUS)], "DNS is compared only")
        self.assertIn(baseline.LOG_HOST + "3.2", written, "the next free row")
        self.assertNotIn(baseline.LOG_HOST + "7.1", written, "additional entries stay")
        self.assertNotIn(F["gateway"]["oid"], written)
        removing = [o for _, b in baseline.plan(rows, list(want), True, tables, scalars, True) for o, v in b if v == 6]
        self.assertEqual(removing, [baseline.LOG_HOST + "7.1"])
        self.assertEqual(baseline.plan(rows, [], True, tables, scalars), [], "only what is ticked")
        with self.assertRaises(ValueError):
            baseline.plan(rows, ["ssh"], False, tables, {**scalars, baseline.SSH_KEYS: 4})


class SendTest(unittest.IsolatedAsyncioTestCase):
    """The requests a new syslog or NTP row takes, as the switch accepted them."""

    async def run_send(self, steps, refuse):
        asked = []

        class Link:
            lock = asyncio.Lock()

            async def ask(self, cmd, *binds):
                asked.append(len(binds))
                if len(asked) in refuse:
                    raise ConnectionError("commitFailed")

        async def link(sw, creds):
            return Link()

        async def warm(sw, creds):
            pass

        with mock.patch.object(baseline.writes, "_link", link), mock.patch.object(baseline.writes, "warm", warm), \
                mock.patch.object(baseline.writes, "_drop", lambda sid: None), \
                mock.patch.object(baseline.hl, "ObjectType", lambda *a: a):
            failed = await baseline.send(mock.Mock(id="one"), {}, steps)
        return asked, failed

    def steps(self, name, item):
        scalars, tables = answers()
        rows = baseline.compare({name: [item]}, baseline.decode(scalars, tables), {})
        return baseline.plan(rows, [name], False, tables, scalars)

    def test_addresses_are_written_and_read_as_text(self):
        steps = self.steps("ntp", "192.0.2.10")
        self.assertIn((baseline.NTP + "3.1", b"192.0.2.10"), steps[0][1])
        self.assertEqual(baseline._host_text(1, b"192.0.2.10\0"), "192.0.2.10", "the switch adds a zero byte")

    async def test_ntp_row_is_activated(self):
        self.assertEqual(await self.run_send(self.steps("ntp", "192.0.2.10"), ()), ([3, 1], []))

    async def test_syslog_row_one_request_after_another(self):
        steps = self.steps("syslog_hosts", "192.0.2.5:1514 udp")
        self.assertEqual(await self.run_send(steps, (1,)), ([1, 1, 1, 1], []), "a refused create is expected")
        asked, failed = await self.run_send(steps, (3,))
        self.assertEqual(asked, [1, 1, 1, 1], "create, type, address refused, then the row is removed")
        self.assertEqual(len(failed), 1)


class PageTest(unittest.TestCase):
    def setUp(self):
        self.scalars, self.tables = answers()
        self.sent = []

        async def fetch(sw):
            return dict(self.scalars), dict(self.tables)

        async def send(sw, creds, steps):
            self.sent += steps
            for _, binds in steps:
                self.scalars.update({o: v for o, v in binds if o in self.scalars})
            return []

        async def poll(sw):
            return {"sys": {"name": sw.id}, "ports": []}

        for name, fn in (("fetch", fetch), ("send", send)):
            patcher = mock.patch.object(baseline, name, fn)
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
            "sites": [{"name": "Hall", "switches": [{"name": "one", "host": "192.0.2.11"}]}]})
        app = web.create_app(self.cfg, poll_fn=poll, poe_fn=poll, led_fn=poll)
        self.admin = self.client(app, "boss", start=True)
        self.viewer = self.client(app, "viewer")     # the same running app: it is started once
        self.sid = self.cfg.all_switches()[0].id
        self.store = store.Store(self.cfg.database)
        self.addCleanup(self.store.close)

    def client(self, app, name, start=False):
        c = TestClient(app, headers=ORIGIN, client=("192.0.2.50", 1))
        if start:
            c.__enter__()
            self.addCleanup(c.__exit__, None, None, None)
        self.assertEqual(c.post("/api/login", json={"username": name, "password": PASSWORD}).status_code, 200)
        return c

    def post(self, path, body, code=200, who=None):
        r = (who or self.admin).post("/api/baseline" + path, json=body)
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def rows(self):
        return {r["item"]: r["state"] for r in self.admin.get("/api/baseline").json()["switches"][0]["rows"]}

    def test_check_accept_and_correct(self):
        self.assertEqual(self.viewer.get("/api/baseline").status_code, 403)
        self.post("", {"values": {"ssh": "on"}}, 403, self.viewer)
        self.assertRegex(self.admin.get("/api/me").headers["x-ui-build"], r"-[0-9a-f]{12}$")
        self.assertIn("app.js?v=" + self.admin.get("/api/me").headers["x-ui-build"], self.admin.get("/").text)
        self.post("", {"values": {"tz_hours": "99"}}, 422)
        self.assertIn("-12 to 13", self.post("/syntax", {"values": {"tz_hours": "99"}})["error"])
        self.assertEqual(self.post("/syntax", {"values": {"ntp": ["192.0.2.1"]}})["error"], "")
        self.post("/syntax", {"values": {}}, 403, self.viewer)
        self.post("", {"values": {"ssh": "on", "telnet": "off", "location": "Hall"}})
        self.post("/check", {"switch_id": self.sid})
        self.assertEqual(self.rows(), {"ssh": "differs", "telnet": "differs", "location": "ok"})
        told = [m for m in self.store.messages_all() if m["topic"] == "baseline"]
        self.post("/check", {"switch_id": self.sid})
        self.assertEqual(len([m for m in self.store.messages_all() if m["topic"] == "baseline"]), len(told))
        self.assertEqual(len(told), 1)

        self.post("/accept", {"switch_id": self.sid, "item": "telnet", "comment": "old tool"})
        self.assertEqual(self.rows()["telnet"], "accepted")
        self.post("/accept", {"switch_id": self.sid, "item": "telnet", "accept": False})
        self.post("/accept-all", {"switch_id": self.sid, "comment": "lab"}, 403, self.viewer)
        self.post("/accept-all", {"switch_id": self.sid, "comment": "lab"})
        self.assertEqual(self.rows(), {"ssh": "accepted", "telnet": "accepted", "location": "ok"})
        self.post("/accept-all", {"switch_id": self.sid}, 409)
        for item in ("ssh", "telnet"):
            self.post("/accept", {"switch_id": self.sid, "item": item, "accept": False})

        apply = {"switch_id": self.sid, "items": ["ssh"]}
        self.post("/apply", apply, 403)                       # writing is not switched on for this switch
        self.assertEqual(self.sent, [])
        r = self.admin.post("/api/writes", json={"user": "writer", "auth_key": "authentication-1",
                                                 "priv_key": "privacy-pass-1", "own_password": PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.admin.post("/api/writes/switch", json={"switch_id": self.sid, "enabled": True, "own_password": PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)
        self.post("/allow", {"switch_id": self.sid, "allowed": True})
        self.post("/apply", {"switch_id": self.sid, "items": ["telnet"], "ssh_login_checked": True}, 409)   # SSH is off
        self.post("/allow", {"switch_id": self.sid, "allowed": False})
        self.post("/apply", apply, 403)                       # PoE writing alone does not allow configuration changes
        self.post("/allow", {"switch_id": self.sid, "allowed": True}, 403, self.viewer)
        self.post("/allow", {"switch_id": self.sid, "allowed": True})
        got = self.post("/apply", apply)
        self.assertEqual((got["written"], got["failed"], got["still"]), (1, [], []))
        seen = self.admin.get("/api/baseline/log", params={"switch_id": self.sid}).json()
        text = "\n".join(seen["lines"])
        for part in ("read SSH", "write SSH: on", "set [", "accepted by the switch", "reading back", "done:"):
            self.assertIn(part, text)
        for secret in ("authentication-1", "privacy-pass-1", "writer\n"):
            self.assertNotIn(secret, text)
        self.assertFalse(seen["running"])
        self.assertEqual(self.viewer.get("/api/baseline/log", params={"switch_id": self.sid}).status_code, 403)
        self.post("/apply", {"switch_id": self.sid, "items": ["telnet"]}, 409)                              # not confirmed
        self.post("/apply", {"switch_id": self.sid, "items": ["telnet"], "ssh_login_checked": True})
        self.assertEqual(self.rows(), {"ssh": "ok", "telnet": "ok", "location": "ok"})
        self.post("/save", {"switch_id": self.sid})
        self.assertEqual(self.sent[-1], ("save configuration", [(baseline.SAVE, 1)]))

        # a second baseline, chosen for this switch, renamed and deleted again
        self.post("/profiles", {"action": "copy", "name": "Default", "to": "Stage"})
        self.post("/profiles", {"action": "add", "name": "stage"}, 409)
        self.post("/profiles", {"action": "add", "name": "x"}, 403, self.viewer)
        self.post("", {"profile": "Stage", "values": {"location": "Stage"}})
        self.post("/assign", {"kind": "switch", "id": self.sid, "name": "Stage"})
        self.assertEqual(self.rows(), {"location": "differs"})
        self.post("/profiles", {"action": "rename", "name": "Stage", "to": "Hall B"})
        self.assertEqual(self.admin.get("/api/baseline").json()["switches"][0]["profile"], "Hall B")
        self.post("/profiles", {"action": "delete", "name": "Default"}, 409)
        self.post("/profiles", {"action": "delete", "name": "Hall B"})
        self.assertEqual(self.rows(), {"ssh": "ok", "telnet": "ok", "location": "ok"})

        # the differences are for administrators only, also for a user who has system messages on
        self.assertTrue([m for m in self.store.messages_all() if m["topic"] == "baseline"])
        r = self.viewer.post("/api/intercom/prefs", json={"system": True})
        seen = self.viewer.get("/api/intercom").json()["items"]
        self.assertEqual([m for m in seen if m.get("topic") == "baseline"], [])


if __name__ == "__main__":
    unittest.main()
