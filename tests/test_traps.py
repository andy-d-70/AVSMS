import asyncio
import copy
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.proto.api import v2c
from starlette.testclient import TestClient

from switch_overview import auth, config, store, traps, web

PASSWORD = "correct-horse-battery"
ORIGIN = {"origin": "http://testserver"}
EID = bytes.fromhex("8000000001020304")
AKEY, PKEY = "authentication-1", "privacy-pass-1"


def port(number, oper="up", tagged=(), neighbor="", alias=""):
    return {"port": number, "ifindex": number, "name": f"0/{number}", "admin": "up", "oper": oper, "alias": alias,
            "untagged": [1], "tagged": list(tagged), "neighbors": [{"address": neighbor}] if neighbor else []}


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class SeenTest(unittest.TestCase):
    def test_refused_senders_are_listed_once_and_the_list_is_bounded(self):
        monitor = traps.Monitor({}, None, clock=lambda: 5.0)
        monitor.hosts = {"192.0.2.1": "sw-1"}
        for _ in range(3):
            self.assertFalse(monitor.allow("198.51.100.9"))
        self.assertEqual(list(monitor.seen.values()), [{"at": 5.0, "from": "198.51.100.9", "result": "unknown sender",
                                                        "kind": "", "port": None, "count": 3}])
        for n in range(traps.SEEN + 5):
            monitor.note(f"192.0.2.{n}", "unknown sender")
        self.assertEqual(len(monitor.seen), traps.SEEN)


class TrapTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ht = Path(tmp.name) / "htpasswd"
        for name in ("boss", "audio", "video"):
            auth.set_htpasswd_user(ht, name, PASSWORD, rounds=4)
        self.cfg = config.parse({
            "web": {"allowed_clients": ["192.0.2.0/24"], "secure_cookies": False},
            "database": str(Path(tmp.name) / "o.db"),
            "auth": {"htpasswd": str(ht), "otp": "off"}, "admins": ["boss"],
            "sites": [{"name": "Hall", "switches": [{"name": "one", "host": "127.0.0.1"},
                                                    {"name": "two", "host": "192.0.2.12"}]}],
        })
        # port 1: link to "two"; 2: a user's port; 3: somebody else's; 4: to be marked important
        self.ports = [port(1, neighbor="192.0.2.12"), port(2, alias="stage box"), port(3), port(4)]
        self.uptime = 1000

        async def poll(sw):
            return {"sys": {"name": sw.id, "uptime_s": self.uptime},
                    "ports": copy.deepcopy(self.ports if sw.id == "one" else [port(1)])}

        async def engine_id(sw):
            return EID

        self.app = web.create_app(self.cfg, poll_fn=poll, engine_fn=engine_id)
        self.admin = self.login("boss")
        for name in ("audio", "video"):
            self.post(self.admin, f"/api/users/htpasswd/{name}", {"role": "viewer", "sites": ["hall"], "own_password": PASSWORD})
        self.audio, self.video = self.login("audio"), self.login("video")
        self.monitor = self.app.state.traps
        self.portal = self.admin.portal
        self.store = store.Store(self.cfg.database)
        self.addCleanup(self.store.close)
        self.now = time.time()
        self.monitor.clock = lambda: self.now
        self.admin.get("/api/switches/one")              # the first poll: what is up and where the uplink is

    def login(self, name):
        client = TestClient(self.app, headers=ORIGIN, client=("192.0.2.50", 1))
        if name == "boss":
            client.__enter__()
            self.addCleanup(client.__exit__, None, None, None)
        self.assertEqual(client.post("/api/login", json={"username": name, "password": PASSWORD}).status_code, 200)
        return client

    def post(self, who, path, body=None, code=200):
        r = who.post(path, json=body or {})
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def enable(self, **more):
        body = {"enabled": True, "port": free_port(), "user": "trapuser", "auth_key": AKEY, "priv_key": PKEY,
                "own_password": PASSWORD, **more}
        return self.post(self.admin, "/api/traps", body)

    def texts(self, who):
        return [m["text"] for m in who.get("/api/intercom").json()["items"] if m["topic"] == "port"]

    def events(self, who):
        return [(e["switch_id"], e["port"], e["kind"]) for e in who.get("/api/events").json()["events"]]

    def link(self, number, up, later=0):
        self.now += later
        self.portal.call(self.monitor.link, "one", number, up, self.now)

    def wait(self, seconds):
        """Lets time pass, and the confirming poll finish."""
        self.now += seconds

        async def tick():
            await self.monitor.tick()
            while any(st.checking for st in self.monitor.ports.values()):
                await asyncio.sleep(0.01)
        self.portal.call(tick)

    def down(self, number):
        self.ports[number - 1]["oper"] = "down"
        self.link(number, False)

    def restrict(self, subject, ports, source="htpasswd", group=False):
        self.post(self.admin, "/api/port-limits", {"switch_id": "one", "source": source, "subject": subject,
                                                   "group": group, "ports": ports})

    # --- the receiver ----------------------------------------------------------------
    def send(self, number, engine=EID, akey=AKEY, pkey=PKEY, level=3, port_number=None):
        async def go():
            sender = hl.SnmpEngine(snmpEngineID=v2c.OctetString(engine))
            if level == 3:
                user = hl.UsmUserData("trapuser", akey, pkey, authProtocol=hl.usmHMAC384SHA512AuthProtocol,
                                      privProtocol=hl.usmAesCfb128Protocol)
            elif level == 2:
                user = hl.UsmUserData("trapuser", akey, authProtocol=hl.usmHMAC384SHA512AuthProtocol)
            else:
                user = hl.UsmUserData("trapuser")
            await hl.send_notification(
                sender, user, await hl.UdpTransportTarget.create(("127.0.0.1", number)), hl.ContextData(), "trap",
                hl.NotificationType(hl.ObjectIdentity(traps.LINK_DOWN)).add_varbinds(
                    (traps.IF_INDEX + str(port_number or 2), v2c.Integer32(port_number or 2)),
                    (traps.IF_ADMIN + str(port_number or 2), v2c.Integer32(1))))
            await asyncio.sleep(0.3)
            sender.close_dispatcher()
        asyncio.run(go())

    def test_only_authenticated_and_encrypted_traps_from_a_switch_count(self):
        shown = self.enable()
        self.assertTrue(shown["status"]["listening"], shown["status"])
        self.assertEqual(shown["status"]["switches"], 2)
        self.assertNotIn(AKEY, str(shown))
        number = shown["port"]
        for wrong in ({"level": 1}, {"level": 2}, {"akey": "wrong-password"}, {"engine": bytes.fromhex("8000000009999999")}):
            self.send(number, **wrong)
        self.assertEqual(self.events(self.admin), [])
        self.assertEqual(self.monitor.counters["weak"], 2)
        self.assertGreaterEqual(self.monitor.counters["rejected"], 1)
        self.ports[1]["oper"] = "down"                      # or a poll in between reports it up again
        self.send(number)
        self.assertEqual(self.events(self.admin), [("one", 2, "down")])
        async def settled():                                # a refresh of the addresses must not bring them back
            while self.monitor.syncing is not None:
                await asyncio.sleep(0.01)
        stop = mock.patch.object(self.monitor, "sync", new=mock.AsyncMock())
        stop.start()
        self.addCleanup(stop.stop)
        self.portal.call(settled)
        self.monitor.hosts = {}                             # an address that is no switch
        self.send(number, port_number=3)
        self.assertEqual(self.monitor.counters["unknown_source"], 1)
        self.assertEqual(self.events(self.admin), [("one", 2, "down")])

    def test_allowed_networks_narrow_it_further(self):
        shown = self.enable(allowed=["192.0.2.0/24"])            # the switch at 127.0.0.1 is outside
        self.assertEqual(shown["allowed"], ["192.0.2.0/24"])
        self.assertEqual(shown["status"]["shut_out"], ["one"])
        self.send(shown["port"])
        self.assertEqual((self.events(self.admin), self.monitor.counters["outside"]), ([], 1))
        shown = self.enable(allowed=["127.0.0.1"], auth_key="", priv_key="")
        self.assertEqual(shown["status"]["shut_out"], ["two"])
        self.ports[1]["oper"] = "down"
        self.send(shown["port"])
        self.assertEqual(self.events(self.admin), [("one", 2, "down")])
        self.monitor.hosts = {}                                  # allowed, but no switch: still refused
        self.assertFalse(self.monitor.allow("127.0.0.1"))
        for wrong in (["nonsense"], ["0.0.0.0/0"], ["2001:db8::/32"]):
            self.post(self.admin, "/api/traps", {"enabled": False, "allowed": wrong, "own_password": PASSWORD}, 422)

    def test_a_flood_is_cut_off_before_decoding(self):
        self.monitor.hosts = {"192.0.2.11": "one"}
        passed = sum(self.monitor.allow("192.0.2.11") for _ in range(500))
        self.assertEqual(passed, traps.PER_WINDOW)
        self.now += traps.WINDOW_S
        self.assertTrue(self.monitor.allow("192.0.2.11"))

    def test_settings_need_complete_keys_and_no_password(self):
        body = {"enabled": True, "port": free_port(), "user": "trapuser", "auth_key": AKEY, "priv_key": PKEY}
        self.post(self.audio, "/api/traps", body, 403)
        self.post(self.admin, "/api/traps", {**body, "priv_key": "", "own_password": PASSWORD}, 422)
        self.post(self.admin, "/api/traps", {**body, "auth_key": "short", "own_password": PASSWORD}, 422)
        self.enable()
        kept = self.enable(auth_key="", priv_key="")             # empty = keep
        self.assertTrue(kept["has_keys"])
        self.assertNotIn(AKEY, self.store.settings_get()["traps"])

    def test_a_port_in_use_is_reported_not_fatal(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as taken:
            taken.bind(("0.0.0.0", 0))
            shown = self.enable(port=taken.getsockname()[1])
        self.assertFalse(shown["status"]["listening"])
        self.assertIn("cannot listen", shown["status"]["error"])

    # --- timing ----------------------------------------------------------------------
    def test_an_uplink_alerts_after_the_delay_and_says_when_it_is_back(self):
        self.enable()
        self.down(1)
        self.wait(29)
        self.assertEqual(self.texts(self.admin), [])
        self.wait(2)
        self.assertEqual(self.texts(self.admin), ["port 1 is down"])
        self.ports[0]["oper"] = "up"
        self.link(1, True, 60)
        self.assertEqual(self.texts(self.admin), ["port 1 is up again", "port 1 is down"])

    def test_a_short_drop_and_a_lost_up_trap_alert_nobody(self):
        self.enable()
        self.down(1)
        self.link(1, True, 5)
        self.wait(60)
        self.link(1, False, 100)          # "up again" gets lost, the switch says up when asked
        self.ports[0]["oper"] = "up"
        self.wait(700)
        self.assertEqual(self.texts(self.admin), [])

    def test_a_flapping_port_is_one_alert_until_it_calms_down(self):
        self.enable()
        for _ in range(5):
            self.down(1)
            self.ports[0]["oper"] = "up"
            self.link(1, True, 5)
        self.assertEqual(self.texts(self.admin), ["port 1 is unstable: 3 drops in 10 minutes"])
        self.wait(601)
        self.assertEqual(self.texts(self.admin)[0], "port 1 is stable again")

    def test_a_port_switched_off_by_an_administrator_is_no_fault(self):
        self.enable()
        self.portal.call(self.monitor.link, "one", 1, False, self.now, True, True)
        self.wait(120)
        self.assertEqual(self.texts(self.admin), [])

    def test_a_poll_finds_an_uplink_that_went_down_without_a_trap(self):
        self.enable()
        self.portal.call(self.monitor.on_poll, "one", {"ports": copy.deepcopy(self.ports)}, self.now)
        self.ports[0]["oper"] = self.ports[2]["oper"] = "down"
        self.now += 100
        self.portal.call(self.monitor.on_poll, "one", {"ports": copy.deepcopy(self.ports)}, self.now)
        self.wait(31)
        self.assertEqual(self.texts(self.admin), ["port 1 is down"])
        self.assertNotIn(("one", 3, "down"), self.events(self.admin))        # an idle user port is no news

    # --- who is told -----------------------------------------------------------------
    def test_uplinks_go_to_the_chosen_users_and_teams(self):
        self.enable()
        self.post(self.admin, "/api/teams", {"name": "Audio", "members": ["htpasswd:audio"]})
        team = str(self.admin.get("/api/teams").json()["teams"][0]["id"])
        self.down(1)
        self.wait(31)
        self.assertEqual((self.texts(self.audio), self.texts(self.video)), ([], []))
        self.post(self.admin, "/api/uplink-alerts", {"scope": "site", "ident": "hall",
                                                     "targets": [{"kind": "team", "name": team}]})
        self.assertEqual((self.texts(self.audio), self.texts(self.video)), (["port 1 is down"], []))
        self.post(self.admin, "/api/uplink-alerts", {"scope": "switch", "ident": "one", "targets": [{"kind": "all"}]})
        self.assertEqual(self.texts(self.video), ["port 1 is down"])
        self.post(self.audio, "/api/uplink-alerts", {"scope": "switch", "ident": "one", "targets": []}, 403)

    def test_a_restricted_recipient_does_not_read_the_name_of_a_trunk(self):
        self.enable()
        self.ports[2].update(tagged=[10, 20], alias="secret trunk")
        self.admin.get("/api/switches/one")
        self.portal.call(self.monitor.state["poller"].poll, self.cfg.switch("one"))
        self.restrict("audio", "2")
        self.post(self.admin, "/api/uplink-alerts", {"scope": "switch", "ident": "one", "targets": [{"kind": "all"}]})
        self.down(3)
        self.wait(31)
        self.assertEqual(self.texts(self.admin), ["port 3 (secret trunk) is down"])
        self.assertEqual(self.texts(self.audio), ["port 3 is down"])

    def test_a_failing_poe_port_alerts_once(self):
        self.enable()
        self.post(self.admin, "/api/port-marks", {"switch_id": "one", "ports": "4"})
        for status in (4, 2, 4, 2, 4):
            self.now += 5
            self.portal.call(self.monitor.power, "one", 4, status, self.now)
        self.assertEqual(self.texts(self.admin), ["port 4: PoE fault"])

    def test_user_ports_and_important_ports(self):
        self.enable()
        self.restrict("audio", "2, 4")
        self.restrict("video", "3")
        self.down(2)
        self.wait(31)
        self.assertEqual(self.texts(self.admin), [])                     # a user port: in the log only
        self.assertEqual(self.texts(self.audio), [])                     # not asked for yet
        self.post(self.audio, "/api/intercom/prefs", {"system": True})
        self.post(self.video, "/api/intercom/prefs", {"system": True})
        self.assertEqual(self.texts(self.audio), ["port 2 (stage box) is down"])
        self.assertEqual(self.texts(self.video), [])
        self.post(self.audio, "/api/intercom/prefs", {"system": False})
        self.post(self.admin, "/api/port-marks", {"switch_id": "one", "ports": "4"})
        self.down(4)
        self.wait(31)
        self.assertEqual(self.texts(self.admin), ["port 4 is down"])
        self.assertEqual(self.texts(self.audio), ["port 4 is down"])      # important: without asking
        self.assertEqual(self.texts(self.video), [])

    def test_the_log_shows_a_user_their_ports_and_the_uplinks(self):
        self.enable()
        self.assertEqual(self.events(self.audio), [])
        self.restrict("audio", "2")
        for number in (1, 2, 3):
            self.down(number)
        self.assertEqual({e[1] for e in self.events(self.admin)}, {1, 2, 3})
        self.assertEqual({e[1] for e in self.events(self.audio)}, {1, 2})
        self.assertEqual(self.events(self.video), [])                     # no ports assigned
        self.assertTrue(self.audio.get("/api/me").json()["events"])
        self.assertFalse(self.video.get("/api/me").json()["events"])

    def test_repeats_are_one_row_with_a_count(self):
        self.enable(flap_count=50)
        for _ in range(4):
            self.down(2)
            self.link(2, True, 5)
        rows = self.admin.get("/api/events").json()["events"]
        self.assertEqual(sorted((r["kind"], r["n"]) for r in rows), [("down", 4), ("up", 4)])
        mine = self.admin.get("/api/events?switch_id=one").json()["events"]             # the card on the page of a switch
        self.assertEqual(sorted((r["kind"], r["n"]) for r in mine), [("down", 4), ("up", 4)])
        self.assertEqual({r["switch_name"] for r in mine}, {self.cfg.switch("one").name})
        self.assertEqual(self.admin.get("/api/events?switch_id=nothing-like-it").json()["events"], [])

    def test_a_restart_is_noticed_by_the_poll(self):
        sw = self.cfg.switch("one")
        self.uptime = 30
        self.portal.call(self.monitor.state["poller"].poll, sw)
        self.assertIn(("one", 0, "restart"), self.events(self.admin))
        self.assertIn("restart", [m["topic"] for m in self.admin.get("/api/intercom").json()["items"]])

    def test_teams_give_ports_and_deleting_them_takes_them(self):
        self.post(self.admin, "/api/teams", {"name": "Audio", "members": ["htpasswd:audio"]})
        self.post(self.admin, "/api/teams", {"name": "audio", "members": []}, 409)
        self.post(self.admin, "/api/teams", {"name": "X", "members": ["htpasswd:nobody"]}, 422)
        self.post(self.audio, "/api/teams", {"name": "Y", "members": []}, 403)
        team = self.admin.get("/api/teams").json()["teams"][0]["id"]
        self.restrict(str(team), "2", source="team", group=True)
        ports = {p["port"]: p.get("access") for p in self.audio.get("/api/switches/one").json()["data"]["ports"]}
        self.assertEqual(ports, {1: "uplink", 2: "own", 3: "outside", 4: "outside"})
        self.assertIsNone(self.video.get("/api/switches/one").json()["data"]["ports"][2].get("access"))
        self.post(self.admin, f"/api/teams/{team}/delete")
        self.assertEqual(self.store.port_limits_all(), [])
