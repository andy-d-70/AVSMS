"""What each SNMP table costs: kept in memory by the poller, never in the stored snapshot; shown to administrators."""
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from switch_overview import auth, config, demo, snmp
from switch_overview.config import SnmpCreds, SwitchCfg
from switch_overview.poller import Poller
from switch_overview.store import Store
from switch_overview.web import create_app

PW = "correct horse battery"
HOME = "192.0.2.10"


class PollerKeepsTimesTest(unittest.TestCase):
    def test_the_times_are_kept_in_memory_and_not_stored(self):
        async def run():
            async def poll_fn(sw):
                return {"model": "M4250", "ports": [], "vlans": {}, "table_ms": {snmp.IF_OPER: [120, 48], snmp.IF_NAME: [80, 48]}}

            sw = SwitchCfg(id="a", name="a", host="192.0.2.1", site_id="s", snmp=SnmpCreds(community="x"))

            class Cfg:
                max_parallel_polls, poll_interval_s, refresh_on_view_s, disabled, client_search_days = 2, 900, 60, {}, 0
                def switch(self, _): return sw
                def all_switches(self): return [sw]

            with tempfile.TemporaryDirectory() as tmp:
                store = Store(str(Path(tmp) / "db"))
                poller = Poller(Cfg(), store, poll_fn)
                self.assertTrue(await poller.poll(sw))
                self.assertEqual(poller.table_times["a"][snmp.IF_OPER], [120, 48])
                stored = store.snapshots_all()
                self.assertTrue(stored)
                self.assertNotIn("table_ms", str(stored))
                poller.forget("a")
                self.assertNotIn("a", poller.table_times)
        asyncio.run(run())

    def test_the_names_are_readable(self):
        self.assertEqual(snmp.TABLE_NAMES[snmp.IF_OPER], "if oper")


class PageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        htp = os.path.join(self.tmp.name, "htpasswd")
        for name in ("alice", "viewer"):
            auth.set_htpasswd_user(htp, name, PW, rounds=4)
        cfg = config.parse({
            "demo": True, "database": os.path.join(self.tmp.name, "t.db"), "admins": ["alice"],
            "web": {"secure_cookies": False, "allowed_clients": ["192.0.2.0/24"]},
            "auth": {"htpasswd": htp, "otp": "off"},
            "sites": [{"name": "Site A", "switches": [{"name": "SW 1", "host": "192.0.2.1"}, {"name": "SW 2", "host": "192.0.2.2"}]}]})
        self.app = create_app(cfg, poll_fn=demo.poll_switch)
        self.base = TestClient(self.app, base_url="http://testserver", client=(HOME, 49999))
        self.base.__enter__()

    def tearDown(self):
        self.base.__exit__(None, None, None)
        self.tmp.cleanup()

    def client(self, user):
        c = TestClient(self.app, base_url="http://testserver", client=(HOME, 50000))
        self.assertEqual(c.post("/api/login", json={"username": user, "password": PW}).status_code, 200)
        return c

    def test_administrators_see_the_shares(self):
        self.assertEqual(self.client("viewer").get("/api/status/tables").status_code, 403)
        admin = self.client("alice")
        poller = self.app.state.writes_poller()
        ids = [s.id for s in poller.cfg.all_switches()]
        poller.table_times.clear()
        poller.table_times[ids[0]] = {snmp.IF_OPER: [300, 48], snmp.IF_NAME: [100, 48]}
        poller.table_times[ids[1]] = {snmp.IF_OPER: [100, 24]}
        d = admin.get("/api/status/tables").json()
        self.assertEqual(d["switches"], 2)
        first = d["rows"][0]
        self.assertEqual((first["table"], first["switches"], first["ms_avg"], first["ms_max"], first["rows_avg"], first["share"]),
                         ("if oper", 2, 200, 300, 36, 80.0))
        self.assertEqual(d["rows"][1]["share"], 20.0)


if __name__ == "__main__":
    unittest.main()
