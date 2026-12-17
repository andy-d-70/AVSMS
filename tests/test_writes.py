"""Restart PoE: who may, what is refused, and that a port never stays off."""
import asyncio
import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from starlette.testclient import TestClient

from switch_overview import auth, config, store, web, writes

PASSWORD = "correct-horse-battery"
ORIGIN = {"origin": "http://testserver"}


def port(number, **more):
    return {"port": number, "ifindex": number, "name": f"0/{number}", "admin": "up", "oper": "up", "alias": "",
            "untagged": [1], "tagged": [], "neighbors": [], "poe": "delivering", **more}


class WritesTest(unittest.TestCase):
    def setUp(self):
        for name, value in {"OFF_S": 0, "ON_WAIT_S": 0, "WATCH_S": 0.2, "WATCH_EVERY_S": 0.05,
                            "RECOVER_EVERY_S": 0.05, "RECOVER_FOR_S": 2}.items():
            patcher = mock.patch.object(writes, name, value)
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
            "sites": [{"name": "Hall", "switches": [{"name": "one", "host": "192.0.2.11"},
                                                    {"name": "two", "host": "192.0.2.12"}]}],
        })
        self.model = "M4250-10G2XF-PoE+"
        self.ports = [port(1), port(2, neighbors=[{"address": "192.0.2.12"}]), port(3, lag="lag 1"), port(4, poe=None)]
        self.sets: list[tuple[str, int, int]] = []
        self.admin_state, self.fail_on, self.fail_off, self.status = 1, False, False, 3
        self.leds, self.led_sets, self.led_fail = [1, 1, 1], [], None

        async def poll(sw):
            return {"sys": {"name": sw.id}, "model": self.model, "ports": copy.deepcopy(self.ports),
                    **({"leds": list(self.leds)} if self.leds else {})}

        async def led(sw, creds, values):
            if not self.leds:
                raise ConnectionError("this switch has no LED control: it needs a newer firmware")
            if values is not None:
                self.led_sets.append(list(values))
                if self.led_fail and self.led_fail(values):
                    raise ConnectionError("no answer")
                self.leds = list(values)
            return list(self.leds)

        self.led = led

        async def poe(sw, creds, number, value):
            if value is not None:
                self.sets.append((sw.host, number, value))
                if value == 1 and self.fail_on:
                    raise ConnectionError("no answer")
                self.admin_state = value
                if value == 2 and self.fail_off:        # arrived, but the answer was lost
                    raise ConnectionError("no answer")
            return self.admin_state, self.status

        self.poll, self.poe = poll, poe
        self.app = web.create_app(self.cfg, poll_fn=poll, poe_fn=poe, led_fn=led)
        self.admin = TestClient(self.app, headers=ORIGIN, client=("192.0.2.50", 1))
        self.admin.__enter__()
        self.addCleanup(self.admin.__exit__, None, None, None)
        self.sign_in(self.admin, "boss")
        self.store = store.Store(self.cfg.database)
        self.addCleanup(self.store.close)

    def sign_in(self, client, name):
        self.assertEqual(client.post("/api/login", json={"username": name, "password": PASSWORD}).status_code, 200)

    def post(self, path, body=None, code=200, who=None):
        r = (who or self.admin).post(path, json=body or {})
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def user(self, code=200, **more):
        return self.post("/api/writes", {"user": "writer", "auth_key": "authentication-1", "priv_key": "privacy-pass-1",
                                         "own_password": PASSWORD, **more}, code)

    def enable(self):
        self.user()
        self.post("/api/writes/switch", {"switch_id": "one", "enabled": True, "own_password": PASSWORD})

    def restart(self, number=1, code=200):
        return self.post(f"/api/switches/one/ports/{number}/poe-restart", code=code)

    def wait(self, state, number="1"):
        for _ in range(100):
            job = self.admin.get("/api/writes/switch/one").json()["jobs"].get(number)
            if job and job["state"] == state:
                return job
            time.sleep(0.05)
        self.fail(f"never {state}: {job}")

    def pending(self):
        return self.store.settings_get().get(writes.PENDING, "")

    def test_off_by_default(self):
        self.restart(code=403)
        self.user()
        self.restart(code=403)
        self.assertEqual(self.sets, [])

    def test_setup_needs_no_password(self):
        self.user(own_password="wrong")                 # administrators are not asked for their password (admin.confirm: dangerous only)
        self.post("/api/writes/switch", {"switch_id": "one", "enabled": True, "own_password": "wrong"})

    def test_switching_off_needs_no_password(self):
        self.enable()
        self.post("/api/writes/switch", {"switch_id": "one", "enabled": False})
        self.restart(code=403)

    def test_passwords_are_sealed_and_never_sent_back(self):
        shown = self.user()
        self.assertNotIn("authentication-1", json.dumps(shown))
        self.assertNotIn("authentication-1", self.store.settings_get()[writes.KEY])

    def test_no_weak_protocols(self):
        self.user(code=422, auth="MD5")
        self.user(code=422, priv="DES")

    def test_viewers_may_nothing(self):
        self.enable()
        self.post("/api/users/htpasswd/viewer", {"role": "viewer", "sites": ["hall"], "own_password": PASSWORD})
        viewer = TestClient(self.app, headers=ORIGIN, client=("192.0.2.51", 1))
        self.sign_in(viewer, "viewer")
        self.assertEqual(viewer.get("/api/writes").status_code, 403)
        self.assertEqual(viewer.get("/api/writes/switch/one").status_code, 403)
        self.post("/api/switches/one/ports/1/poe-restart", code=403, who=viewer)
        self.assertEqual(self.sets, [])

    def test_other_origin(self):
        self.enable()
        r = self.admin.post("/api/switches/one/ports/1/poe-restart", headers={"origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.sets, [])

    def test_frozen(self):
        self.enable()
        self.post("/api/freeze", {"frozen": True, "secret": PASSWORD})
        self.restart(code=423)
        self.assertEqual(self.sets, [])

    def test_restart(self):
        self.enable()
        self.restart()
        self.wait("done")
        self.assertEqual(self.sets, [("192.0.2.11", 1, 2), ("192.0.2.11", 1, 1)])
        self.assertEqual(self.pending(), "")
        rows = self.store._db.execute("SELECT * FROM admin_journal").fetchall()
        self.assertIn("poe_restart", str([tuple(r) for r in rows]))

    def test_nothing_draws_power_afterwards(self):
        self.enable()
        self.status = 2
        self.restart()
        self.wait("quiet")

    def test_link_to_a_switch(self):
        self.enable()
        self.assertIn("another switch", self.restart(2, 409)["detail"])
        self.assertEqual(self.sets, [])

    def test_remembered_uplink(self):
        self.enable()
        self.ports[0]["oper"] = "down"              # the neighbour is gone, what the port was is not
        self.store.uplink_ports_set("one", {1: True, 2: True})
        self.app.state.traps.uplinks["one"] = {1: True, 2: True}
        self.restart(code=409)

    def test_link_aggregation(self):
        self.enable()
        self.restart(3, 409)

    def test_no_poe(self):
        self.enable()
        self.restart(4, 404)
        self.restart(99, 404)

    def test_other_models(self):
        self.enable()
        self.model = "M4350-24G4XF"
        self.restart(code=409)
        self.assertEqual(self.sets, [])

    def test_poe_already_off(self):
        self.enable()
        self.admin_state = 2
        self.restart(code=409)
        self.assertEqual(self.sets, [])

    def test_address_changed_since_it_was_allowed(self):
        self.enable()
        values = writes.load(self.store.settings_get())
        values["switches"]["one"] = "192.0.2.99"
        self.store.settings_set({writes.KEY: json.dumps(values)})
        self.restart(code=403)

    def test_lost_answer_to_off(self):
        self.enable()
        self.fail_off = True
        self.restart()
        self.wait("failed")
        self.assertEqual(self.admin_state, 1)
        self.assertEqual(self.pending(), "")

    def test_on_fails_then_recovers(self):
        self.enable()
        self.fail_on = True
        self.restart()
        self.wait("stuck")
        self.assertIn("one|1", self.pending())
        self.restart(code=409)                      # the switch stays busy
        self.fail_on = False
        self.wait("quiet")
        self.assertEqual(self.admin_state, 1)
        self.assertEqual(self.pending(), "")

    def test_after_a_crash_the_port_is_switched_on(self):
        self.enable()
        self.store.settings_set({writes.PENDING: json.dumps({"one|1": {"host": "192.0.2.11", "at": time.time()}})})
        self.admin_state = 2

        async def run():
            state = {"store": self.store}
            cycler = writes.Cycler(state, self.cfg, self.poe)
            await cycler.start()
            await asyncio.gather(*cycler.tasks)

        asyncio.run(run())
        self.assertEqual(self.admin_state, 1)
        self.assertEqual(self.pending(), "")

    def test_stopping_the_app_switches_on(self):
        async def run():
            cycler = writes.Cycler({"store": self.store}, self.cfg, self.poe)
            sw = self.cfg.switch("one")
            cycler.jobs["one", 1] = {"state": "running", "text": ""}
            await cycler._note("one|1", {"host": sw.host, "at": 0})
            with mock.patch.object(writes, "OFF_S", 60):
                cycler._spawn(cycler._cycle(sw, {}, 1, {"username": "boss", "source": "htpasswd"}, "-"))
                await asyncio.sleep(0.1)
                self.assertEqual(self.admin_state, 2)
                await cycler.stop()

        asyncio.run(run())
        self.assertEqual(self.admin_state, 1)
        self.assertEqual(self.pending(), "")

    # --- LEDs ---------------------------------------------------------------------------
    def locate(self, code=200):
        return self.post("/api/switches/one/locate", code=code)

    def test_locate_blinks_and_restores(self):
        self.enable()
        self.leds = [1, 0, 1]
        with mock.patch.object(writes, "LOCATE_S", 0.3), mock.patch.object(writes, "BLINK_S", 0.05):
            self.locate()
            self.wait("done", "leds")
        self.assertIn([0, 0, 0], self.led_sets)
        self.assertIn([1, 1, 1], self.led_sets)
        self.assertEqual(self.leds, [1, 0, 1])
        self.assertEqual(self.pending(), "")
        trace = self.admin.get("/api/writes/switch/one").json()["jobs"]["leds"]["trace"]       # for the debug console
        self.assertTrue(any("the switch answered in" in line for line in trace), trace)
        self.assertIn("LEDs set back: ok", trace[-1])
        self.assertGreaterEqual(len(self.led_sets), 4)                 # several changes, not one off and on

    def test_a_poll_during_the_blinking_does_not_stay(self):
        self.enable()
        with mock.patch.object(writes, "LOCATE_S", 1.5), mock.patch.object(writes, "BLINK_S", 0.05):
            self.locate()
            time.sleep(0.5)
            self.store.save_ok("one", time.time(), {"sys": {}, "ports": [], "leds": [0, 0, 0]}, 0.1)
            self.wait("done", "leds")
        self.assertEqual(self.admin.get("/api/writes/switch/one").json()["leds"], [1, 1, 1])

    def test_locate_is_done_without_waiting_for_a_full_read(self):
        self.enable()
        poller, plain = self.app.state.writes_poller(), None
        plain = poller.poll
        read = []

        async def slow(sw):
            await asyncio.sleep(3)
            read.append(sw.id)
            return await plain(sw)

        with mock.patch.object(writes, "LOCATE_S", 0.2), mock.patch.object(writes, "BLINK_S", 0.05):
            self.locate()
            poller.poll = slow
            self.wait("done", "leds")
        self.assertEqual(read, [])
        poller.poll = plain

    def test_locate_a_dark_switch_starts_with_light(self):
        self.enable()
        self.leds = [0, 0, 0]
        with mock.patch.object(writes, "LOCATE_S", 0.2), mock.patch.object(writes, "BLINK_S", 0.05):
            self.locate()
            self.wait("done", "leds")
        self.assertEqual(self.led_sets[0], [1, 1, 1])
        self.assertEqual(self.leds, [0, 0, 0])

    def test_leds_cannot_be_set_back_then_recover(self):
        self.enable()
        self.leds = [1, 0, 1]
        self.led_fail = lambda values: values == [1, 0, 1]
        with mock.patch.object(writes, "LOCATE_S", 0.2), mock.patch.object(writes, "BLINK_S", 0.05):
            self.locate()
            self.wait("stuck", "leds")
        self.assertIn("one|leds", self.pending())
        self.restart(code=409)
        self.led_fail = None
        self.wait("quiet", "leds")
        self.assertEqual(self.leds, [1, 0, 1])
        self.assertEqual(self.pending(), "")

    def test_after_a_crash_the_leds_are_set_back(self):
        self.enable()
        self.leds = [0, 0, 0]
        self.store.settings_set({writes.PENDING: json.dumps({"one|leds": {"host": "192.0.2.11", "restore": [1, 1, 0]}})})

        async def run():
            cycler = writes.Cycler({"store": self.store}, self.cfg, self.poe, self.led)
            await cycler.start()
            await asyncio.gather(*cycler.tasks)

        asyncio.run(run())
        self.assertEqual(self.leds, [1, 1, 0])
        self.assertEqual(self.pending(), "")

    def test_a_damaged_note_does_not_stop_the_start(self):
        self.store.settings_set({writes.PENDING: json.dumps({"one|x": {}, "one|leds": {"host": "192.0.2.11"}, "one|2": 5})})

        async def run():
            cycler = writes.Cycler({"store": self.store}, self.cfg, self.poe, self.led)
            await cycler.start()
            self.assertFalse(cycler.tasks or cycler.busy)

        asyncio.run(run())
        self.assertEqual(self.pending(), "")

    def test_dark_mode(self):
        self.enable()
        self.post("/api/switches/one/dark-mode", {"on": True})
        self.assertEqual(self.leds, [0, 0, 0])
        self.assertEqual(self.admin.get("/api/writes/switch/one").json()["leds"], [0, 0, 0])
        self.post("/api/switches/one/dark-mode", {"on": False})
        self.assertEqual(self.leds, [1, 1, 1])

    def test_leds_off_by_default(self):
        self.locate(code=403)
        self.post("/api/switches/one/dark-mode", {"on": True}, 403)
        self.assertEqual(self.led_sets, [])

    def test_old_firmware(self):
        self.enable()
        self.leds = None
        self.assertIn("newer firmware", self.locate(502)["detail"])
        self.post("/api/switches/one/dark-mode", {"on": True}, 502)
        self.assertEqual(self.pending(), "")

    def test_leds_frozen(self):
        self.enable()
        self.post("/api/freeze", {"frozen": True, "secret": PASSWORD})
        self.locate(code=423)
        self.post("/api/switches/one/dark-mode", {"on": True}, 423)

    def test_leds_viewers_may_nothing(self):
        self.enable()
        self.post("/api/users/htpasswd/viewer", {"role": "viewer", "sites": ["hall"], "own_password": PASSWORD})
        viewer = TestClient(self.app, headers=ORIGIN, client=("192.0.2.51", 1))
        self.sign_in(viewer, "viewer")
        self.post("/api/switches/one/locate", code=403, who=viewer)
        self.post("/api/switches/one/dark-mode", {"on": True}, 403, who=viewer)
        self.assertEqual(self.led_sets, [])


class DetectionTest(unittest.TestCase):
    def test_led_capability(self):
        from switch_overview import snmp

        class Session:
            def __init__(self, values):
                self.values = values

            async def get(self, oids):
                return dict(zip(oids, self.values))

        self.assertEqual(asyncio.run(snmp.led_modes(Session([1, 0, 1]))), [1, 0, 1])
        self.assertIsNone(asyncio.run(snmp.led_modes(Session([None, None, None]))))

    def test_boot_code(self):
        from switch_overview import snmp
        both = snmp.hardware({snmp.SYS_DESCR: b"M4250 Managed Switch, 1.2.3.4, U-Boot 5.6.7.8"}, {})
        self.assertEqual((both["firmware"], both["boot"]), ("1.2.3.4", "5.6.7.8"))
        self.assertNotIn("boot", snmp.hardware({snmp.SYS_DESCR: b"M4250 Managed Switch, 1.2.3.4"}, {}))
        self.assertNotIn("boot", snmp.hardware({snmp.SYS_DESCR: b"M4250, 1.2.3.4, software 1.2.3.4"}, {}))


if __name__ == "__main__":
    unittest.main()
