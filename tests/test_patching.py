"""Patching ports: what is allowed, the order on the switch, undo, saving, and what happens when things fail."""
import asyncio
import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from starlette.testclient import TestClient

from switch_overview import auth, config, patching, snmp, store, web, writes

PASSWORD = "correct-horse-battery"
ORIGIN = {"origin": "http://testserver"}


def bits(*ports):
    out = bytearray(2)
    for p in ports:
        out[(p - 1) // 8] |= 0x80 >> (p - 1) % 8
    return bytes(out)


class FakeSwitch:
    """Answers like the M4250: port lists per VLAN, a PVID per port, a save that completes."""

    def __init__(self):
        self.values = {}
        for vid, untagged, tagged in ((10, (1, 2, 3, 4, 5, 6), (8,)), (20, (7,), (8,)), (30, (), ()), (40, (), (5,))):
            self.values[f"{patching.EGRESS}.{vid}"] = bits(*untagged, *tagged)
            self.values[f"{patching.UNTAGGED}.{vid}"] = bits(*untagged)
        for p in range(1, 9):
            self.values[f"{patching.PVID}.{p}"] = 20 if p == 7 else 10
            self.values[f"{patching.BASE_IFINDEX}.{p}"] = p
            self.values[f"{patching.IF_NAME}.{p}"] = f"0/{p}".encode()
        self.values[patching.SAVE_STATE] = 1
        self.values[f"{snmp.LAG_ATTACHED}.4"] = 1004
        self.neighbour(8, "two", "192.0.2.12")
        self.sets = []
        self.fail = lambda oid, value: False
        self.save_result = 3

    def neighbour(self, port, name, address):
        self.values[f"{snmp.LLDP_REM_SYS_NAME}.0.{port}.1"] = name.encode()
        self.values[f"{snmp.LLDP_REM_MAN_ADDR}.0.{port}.1.1.4.{address}"] = 2

    async def get(self, oids):
        return [self.values.get(o) for o in oids]

    async def walk(self, base):
        return {o[len(base) + 1:]: v for o, v in self.values.items() if o.startswith(base + ".")}

    async def set(self, values):
        for oid, value in values:
            if self.fail(oid, value):
                raise ConnectionError("no answer")
        for oid, value in values:
            self.sets.append((oid, value))
            self.values[oid] = value
            if oid == patching.SAVE:
                self.values[patching.SAVE_STATE] = self.save_result

    async def run(self, sw, creds, work):
        return await work(self)

    def port(self, n):
        egress = {v: self.values[f"{patching.EGRESS}.{v}"] for v in (10, 20, 30, 40)}
        untagged = {v: self.values[f"{patching.UNTAGGED}.{v}"] for v in (10, 20, 30, 40)}
        return (*patching.of_port(egress, untagged, n), self.values[f"{patching.PVID}.{n}"])

    @property
    def saves(self):
        return sum(1 for oid, _ in self.sets if oid == patching.SAVE)


class MoveTest(unittest.TestCase):
    def setUp(self):
        self.sw = FakeSwitch()

    def test_order_as_tried_on_hardware(self):
        asyncio.run(patching.move(self.sw, 3, 20))
        self.assertEqual([oid for oid, _ in self.sw.sets], [f"{patching.EGRESS}.20", f"{patching.UNTAGGED}.20",
                         f"{patching.PVID}.3", f"{patching.EGRESS}.10", f"{patching.UNTAGGED}.10"])
        self.assertEqual(self.sw.port(3), ([20], [], 20))

    def test_only_the_one_port_changes(self):
        before = {n: self.sw.port(n) for n in range(1, 9) if n != 3}
        asyncio.run(patching.move(self.sw, 3, 20))
        self.assertEqual({n: self.sw.port(n) for n in range(1, 9) if n != 3}, before)

    def test_notices_when_something_else_changed(self):
        plain = self.sw.set

        async def meddling(values):
            await plain(values)
            if values[0][0] == f"{patching.PVID}.3":
                key = f"{patching.EGRESS}.30"
                self.sw.values[key] = patching.with_bit(self.sw.values[key], 6, True)

        self.sw.set = meddling
        with self.assertRaisesRegex(ConnectionError, "more than this port changed.*VLAN 30"):
            asyncio.run(patching.move(self.sw, 3, 20))

    def test_finishes_what_was_half_done(self):
        v = self.sw.values
        v[f"{patching.EGRESS}.20"] = patching.with_bit(v[f"{patching.EGRESS}.20"], 3, True)
        v[f"{patching.UNTAGGED}.20"] = patching.with_bit(v[f"{patching.UNTAGGED}.20"], 3, True)
        asyncio.run(patching.move(self.sw, 3, 10))
        self.assertEqual(self.sw.port(3), ([10], [], 10))

    def test_a_vlan_that_is_not_there(self):
        with self.assertRaises(ConnectionError):
            asyncio.run(patching.move(self.sw, 3, 999))
        self.assertEqual(self.sw.sets, [])

    def test_many_objects_go_in_several_requests(self):
        sizes = []

        class Dev:
            async def get(self, oids):
                sizes.append(len(oids))
                return list(oids)

        oids = [f"1.3.{n}" for n in range(96)]
        self.assertEqual(asyncio.run(patching.get_many(Dev(), oids)), oids)
        self.assertEqual(sizes, [20, 20, 20, 20, 16])

    def test_nothing_else_is_writable(self):
        for oid, value in (("1.3.6.1.4.1.4526.10.1.3.2.0", 1), ("1.3.6.1.4.1.4526.10.1.3.10.0", 1),
                           (patching.SAVE, 2), ("1.3.6.1.2.1.1.5.0", b"name")):
            with self.assertRaises(ValueError):
                asyncio.run(patching._set(self.sw, [(oid, value)]))
        self.assertEqual(self.sw.sets, [])


def port(number, **more):
    return {"port": number, "ifindex": number, "name": f"0/{number}", "admin": "up", "oper": "up", "alias": "",
            "untagged": [10], "tagged": [], "neighbors": [], "poe": "delivering", **more}


class PatchTest(unittest.TestCase):
    def setUp(self):
        for module, name, value in ((writes, "OFF_S", 0), (writes, "ON_WAIT_S", 0), (writes, "RECOVER_EVERY_S", 0.05),
                                    (writes, "RECOVER_FOR_S", 2), (patching, "SAVE_POLL_S", 0.01), (patching, "SAVE_FOR_S", 0.3)):
            patcher = mock.patch.object(module, name, value)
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
        self.sw = FakeSwitch()
        self.model = "M4250-10G2XF-PoE+"
        self.polls = 0
        self.ports = [port(1, alias="stage box"), port(2), port(3), port(4, lag="lag 1"), port(5), port(6), port(7, poe=None),
                      port(8, neighbors=[{"address": "192.0.2.12"}], tagged=[20])]
        self.poe: list[tuple[int, int]] = []
        self.poe_on_fails = False
        admin_state = {}

        async def poll(sw):
            self.polls += sw.id == "one"
            return {"sys": {"name": sw.id}, "model": self.model, "vlans": {"10": "audio", "20": "video"},
                    "ports": copy.deepcopy(self.ports) if sw.id == "one" else []}

        async def poe(sw, creds, number, value):
            if value is not None:
                if value == 1 and self.poe_on_fails:
                    raise ConnectionError("no answer")
                self.poe.append((number, value))
                admin_state[number] = value
            return admin_state.get(number, 1), 3

        self.app = web.create_app(self.cfg, poll_fn=poll, poe_fn=poe, patch_fn=self.sw.run)
        self.admin = TestClient(self.app, headers=ORIGIN, client=("192.0.2.50", 1))
        self.admin.__enter__()
        self.addCleanup(self.admin.__exit__, None, None, None)
        self.sign_in(self.admin, "boss")
        self.store = store.Store(self.cfg.database)
        self.addCleanup(self.store.close)
        self.post("/api/writes", {"user": "writer", "auth_key": "authentication-1", "priv_key": "privacy-pass-1", "own_password": PASSWORD})
        self.enable(True)

    def sign_in(self, client, name):
        self.assertEqual(client.post("/api/login", json={"username": name, "password": PASSWORD}).status_code, 200)

    def post(self, path, body=None, code=200, who=None):
        r = (who or self.admin).post(path, json=body or {})
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def enable(self, on):
        self.post("/api/writes/switch", {"switch_id": "one", "enabled": on, "own_password": PASSWORD})

    def preview(self, ports, vlan=20, code=200):
        return self.post("/api/switches/one/patch/preview", {"ports": ports, "vlan": vlan}, code)

    def patch(self, ports=(1,), vlan=20, save=True, restart=False, code=200, was=10):
        return self.post("/api/switches/one/patch", {"vlan": vlan, "save": save,
                         "ports": [{"port": p, "was": was, "restart": restart} for p in ports]}, code)

    def shown(self):
        return self.admin.get("/api/patch/switch/one").json()

    def wait(self):
        for _ in range(100):
            job = self.shown()["job"]
            if job and job["state"] != "running":
                return job
            time.sleep(0.05)
        self.fail("the job never ended")

    def test_preview(self):
        found = {p["port"]: p for p in self.preview([1, 4, 5, 7, 8])["ports"]}
        self.assertTrue(found[1]["ok"] and found[1]["now"] == 10 and found[1]["alias"] == "stage box" and found[1]["poe"])
        self.assertIn("link aggregation", found[4]["reason"])
        self.assertIn("tagged", found[5]["reason"])
        self.assertTrue(found[7]["ok"] and found[7]["now"] == 20)
        self.assertIn("another switch", found[8]["reason"])
        self.assertEqual(self.sw.sets, [])

    def test_no_full_read_before_patching(self):
        self.store.save_ok("one", time.time(), {"model": self.model, "vlans": {}, "ports": self.ports}, 0.1)
        polls = []
        poller = self.app.state.patch_poller()
        plain = poller.poll

        async def counted(sw):
            polls.append(list(self.sw.sets))
            return await plain(sw)

        poller.poll = counted
        try:
            self.preview([1])
            self.patch(save=False)
            self.wait()
            self.assertNotIn([], polls)          # no poll while nothing had been written yet
        finally:
            poller.poll = plain

    def test_a_switch_plugged_in_since_the_last_poll_is_refused(self):
        self.store.save_ok("one", time.time(), {"model": self.model, "vlans": {}, "ports": self.ports}, 0.1)
        self.sw.neighbour(2, "two", "192.0.2.12")
        found = self.preview([2])["ports"][0]
        self.assertIn("another switch", found["reason"])
        self.patch((2,), code=409)
        self.assertEqual(self.sw.sets, [])

    def test_a_port_put_into_an_aggregation_since_the_last_poll_is_refused(self):
        self.store.save_ok("one", time.time(), {"model": self.model, "vlans": {}, "ports": self.ports}, 0.1)
        self.sw.values[f"{snmp.LAG_ATTACHED}.3"] = 1003
        self.patch((3,), code=409)
        self.assertEqual(self.sw.sets, [])

    def test_vlan_not_on_the_switch(self):
        self.assertIn("not on this switch", self.preview([1], vlan=999, code=409)["detail"])

    def test_vlan_not_on_the_uplink(self):
        self.assertIn("not on the uplink", self.preview([1], vlan=30, code=409)["detail"])
        self.patch(vlan=30, code=409)
        self.assertEqual(self.sw.sets, [])

    def test_patch_and_save(self):
        self.patch((1, 2))
        job = self.wait()
        self.assertEqual((job["state"], job["saved"], job["error"]), ("done", True, ""))
        self.assertEqual((self.sw.port(1), self.sw.port(2), self.sw.port(3)), (([20], [], 20), ([20], [], 20), ([10], [], 10)))
        self.assertEqual(self.sw.saves, 1)
        self.assertEqual(self.shown()["unsaved"], [])
        rows = str([tuple(r) for r in self.store._db.execute("SELECT * FROM admin_journal").fetchall()])
        self.assertIn("VLAN 10 -> 20: ok", rows)
        self.assertIn("boss", rows)

    def test_done_without_waiting_for_a_full_read_and_the_new_vlan_is_shown(self):
        self.admin.get("/api/switches/one")
        self.store.save_ok("one", time.time(), {"model": self.model, "vlans": {}, "ports": self.ports}, 0.1)
        poller = self.app.state.patch_poller()
        plain, finished = poller.poll, []

        async def slow(sw):
            await asyncio.sleep(2.5)
            ok = await plain(sw)
            finished.append(sw.id)
            return ok

        poller.poll = slow
        try:
            self.patch(save=False)
            self.wait()
            self.assertEqual(finished, [])
            shown = self.admin.get("/api/switches/one").json()["data"]["ports"]
            self.assertEqual(next(p for p in shown if p["port"] == 1)["untagged"], [20])
            self.assertEqual(next(p for p in shown if p["port"] == 2)["untagged"], [10])
        finally:
            poller.poll = plain

    def test_patch_only_then_save(self):
        self.patch(save=False)
        self.wait()
        self.assertEqual(self.sw.saves, 0)
        self.assertEqual([(e["port"], e["from"], e["to"], e["by"]) for e in self.shown()["unsaved"]], [(1, 10, 20, "boss")])
        self.assertEqual(self.admin.get("/api/patch/unsaved").json()["switches"], [{"id": "one", "name": "one", "ports": 1}])
        self.post("/api/switches/one/save")
        self.assertEqual(self.sw.saves, 1)
        self.assertEqual(self.shown()["unsaved"], [])

    def test_undo(self):
        self.patch((1, 2), save=False)
        self.assertTrue(self.wait()["undo"])
        self.post("/api/switches/one/patch/undo")
        job = self.wait()
        self.assertFalse(job["undo"])
        self.assertEqual((self.sw.port(1), self.sw.port(2)), (([10], [], 10), ([10], [], 10)))
        self.assertEqual((self.shown()["unsaved"], self.sw.saves), ([], 0))

    def test_undo_of_a_saved_patch_saves_again(self):
        self.patch()
        self.wait()
        self.post("/api/switches/one/patch/undo")
        self.assertTrue(self.wait()["saved"])
        self.assertEqual((self.sw.port(1), self.sw.saves), (([10], [], 10), 2))

    def test_somebody_else_was_faster(self):
        self.assertIn("meanwhile", self.patch(was=30, code=409)["detail"])
        self.assertEqual(self.sw.sets, [])

    def test_one_refused_port_refuses_the_job(self):
        self.patch((1, 8), code=409)
        self.assertEqual(self.sw.sets, [])

    def test_a_port_fails_halfway(self):
        self.sw.fail = lambda oid, value: oid == f"{patching.PVID}.2" and value == 20
        self.patch((1, 2, 3))
        job = self.wait()
        self.assertEqual(job["state"], "failed")
        self.assertEqual([job["ports"][p]["state"] for p in ("1", "2", "3")], ["ok", "failed", "not done"])
        self.assertEqual((self.sw.port(2), self.sw.port(3)), (([10], [], 10), ([10], [], 10)))
        self.assertEqual(self.sw.saves, 0)
        self.assertEqual([e["port"] for e in self.shown()["unsaved"]], [1])

    def test_the_save_fails(self):
        self.sw.save_result = 4
        self.patch()
        job = self.wait()
        self.assertEqual(job["state"], "failed")
        self.assertIn("NOT saved", job["error"])
        self.assertEqual([e["port"] for e in self.shown()["unsaved"]], [1])

    def test_the_save_is_never_confirmed(self):
        self.sw.save_result = 2
        self.patch()
        self.assertIn("did not confirm", self.wait()["error"])

    def test_restart_comes_before_the_save(self):
        self.patch(restart=True)
        job = self.wait()
        self.assertTrue(job["saved"])
        self.assertEqual(self.poe, [(1, 2), (1, 1)])

    def test_no_save_while_power_is_not_back(self):
        self.poe_on_fails = True
        self.patch(restart=True)
        job = self.wait()
        self.assertEqual(job["state"], "failed")
        self.assertIn("could not be switched on", job["error"])
        self.assertEqual(self.sw.saves, 0)
        self.post("/api/switches/one/save", code=409)
        self.assertEqual(self.sw.saves, 0)
        self.poe_on_fails = False

    def test_the_switch_stays_locked_until_power_is_back(self):
        with mock.patch.object(writes, "RECOVER_FOR_S", 60):
            self.poe_on_fails = True
            self.patch(restart=True)
            self.wait()
            self.assertIn("something else is running", self.patch((2,), code=409)["detail"])
            self.poe_on_fails = False
            for _ in range(100):
                if "one" not in self.app.state.patch_busy():
                    break
                time.sleep(0.05)
            self.patch((2,), save=False)
            self.wait()
            self.assertEqual(self.sw.port(2), ([20], [], 20))

    def test_a_port_that_cannot_be_put_back_is_retried_and_blocks_saving(self):
        with mock.patch.object(writes, "RECOVER_FOR_S", 60):
            self.sw.fail = lambda oid, value: oid == f"{patching.PVID}.1" or (
                oid == f"{patching.EGRESS}.20" and not patching.has(value, 1))
            self.patch()
            job = self.wait()
            self.assertEqual(job["ports"]["1"]["state"], "stuck")
            self.assertIn("could not be put back", job["error"])
            self.assertIn("something else is running", self.post("/api/switches/one/save", code=409)["detail"])
            self.assertEqual(self.sw.saves, 0)
            self.sw.fail = lambda oid, value: False
            for _ in range(100):
                if "one" not in self.app.state.patch_busy():
                    break
                time.sleep(0.05)
            self.assertEqual(self.sw.port(1), ([10], [], 10))
            self.post("/api/switches/one/save")

    def test_not_switched_on_for_the_switch(self):
        self.enable(False)
        self.preview([1], code=403)
        self.patch(code=403)
        self.post("/api/switches/one/save", code=403)
        self.assertEqual(self.sw.sets, [])

    def test_other_models(self):
        self.model = "M4350-24G4XF"
        self.store.save_ok("one", time.time(), {"model": self.model, "vlans": {}, "ports": []}, 0.1)
        self.patch(code=409)
        self.assertEqual(self.sw.sets, [])

    def test_viewers_may_nothing(self):
        self.post("/api/users/htpasswd/viewer", {"role": "viewer", "sites": ["hall"], "own_password": PASSWORD})
        viewer = TestClient(self.app, headers=ORIGIN, client=("192.0.2.51", 1))
        self.sign_in(viewer, "viewer")
        self.assertEqual(viewer.get("/api/patch/switch/one").status_code, 403)
        self.assertEqual(viewer.get("/api/patch/unsaved").status_code, 403)
        for path, body in (("patch/preview", {"ports": [1], "vlan": 20}), ("patch", {"vlan": 20, "ports": [{"port": 1, "was": 10}]}),
                           ("patch/undo", {}), ("save", {})):
            self.post(f"/api/switches/one/{path}", body, 403, who=viewer)
        self.assertEqual(self.sw.sets, [])

    def test_frozen(self):
        self.post("/api/freeze", {"frozen": True, "secret": PASSWORD})
        self.patch(code=423)
        self.post("/api/switches/one/save", code=423)
        self.assertEqual(self.sw.sets, [])

    def test_other_origin(self):
        r = self.admin.post("/api/switches/one/save", headers={"origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)

    def after_a_crash(self, note):
        self.store.settings_set({patching.PENDING: json.dumps(note)})

        async def run():
            class Poller:
                async def poll(self, sw):
                    return True
            state = {"store": self.store, "poller": Poller()}
            p = patching.Patcher(state, self.cfg, writes.Cycler(state, self.cfg, None), self.sw.run)
            await p.start()
            await asyncio.gather(*p.tasks)
            self.assertFalse(p.busy)
            return p

        return asyncio.run(run())

    def test_after_a_crash_a_half_moved_port_is_put_back(self):
        v = self.sw.values
        v[f"{patching.EGRESS}.20"] = patching.with_bit(v[f"{patching.EGRESS}.20"], 1, True)
        v[f"{patching.UNTAGGED}.20"] = patching.with_bit(v[f"{patching.UNTAGGED}.20"], 1, True)
        self.after_a_crash({"one": {"host": "192.0.2.11", "ports": {"1": {"from": 10, "to": 20}}}})
        self.assertEqual(self.sw.port(1), ([10], [], 10))
        self.assertFalse(self.store.settings_get().get(patching.PENDING))

    def test_after_a_crash_a_finished_port_stays_and_is_unsaved(self):
        asyncio.run(patching.move(self.sw, 1, 20))
        p = self.after_a_crash({"one": {"host": "192.0.2.11", "ports": {"1": {"from": 10, "to": 20}}}})
        self.assertEqual(self.sw.port(1), ([20], [], 20))
        self.assertEqual([e["port"] for e in p.unsaved["one"]], [1])

    def test_a_damaged_note_does_not_stop_the_start(self):
        self.after_a_crash({"one": {"host": "x"}, "two": 5})
        self.assertEqual(self.sw.sets, [])


if __name__ == "__main__":
    unittest.main()
