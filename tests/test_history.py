"""Change history, the new port fields, live refresh and the multi-site map."""
import asyncio
import copy
import tempfile
import time
import unittest
from pathlib import Path

from switch_overview import history, snmp, topology, vlans
from switch_overview.config import SiteCfg, SnmpCreds, SwitchCfg
from switch_overview.poller import Poller
from switch_overview.store import Store


def port(n, **extra):
    return {"port": n, "untagged": [1], "tagged": [], "pvid": 1, "alias": "", "admin": "up", "oper": "up", **extra}


def snap(**ports):
    return {"model": "M4250", "vlans": {"1": "default", "10": "Dante"}, "ports": [port(1, **ports), port(2)]}


class ChangesTest(unittest.TestCase):
    def test_settings_are_noted_but_link_state_is_not(self):
        new = snap(untagged=[10], pvid=10, tagged=[20], alias="Stage", admin="down")
        self.assertEqual([t for _, t in history.changes(snap(), new)],
                         ["untagged VLAN: 1 → 10", "tagged VLANs: +20", "description: “” → “Stage”", "port disabled"])
        self.assertEqual(history.changes(snap(), snap(oper="down")), [])

    def test_failed_vlan_read_is_no_change(self):
        broken = {**snap(untagged=[], pvid=None), "vlans": {}}
        self.assertEqual(history.changes(snap(), broken), [])

    def test_store_keeps_a_limited_history_and_forgets_removed_switches(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp) / "db"))
            now = time.time()
            store.save_ok("a", now - 100, snap())
            self.assertEqual(store.changes_of("a"), [])
            for i in range(history.KEEP_PER_SWITCH + 20):
                store.save_ok("a", now + i, snap(alias=f"n{i}"))
            self.assertEqual(len(store.changes_of("a")), history.SHOWN)
            self.assertEqual(store.changes_of("a")[0]["port"], 1)
            count = store._db.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
            self.assertEqual(count, history.KEEP_PER_SWITCH)
            store.prune(set())
            self.assertEqual(store.changes_of("a"), [])


class LiveTest(unittest.TestCase):
    def test_a_shorter_age_polls_sooner(self):
        async def run():
            polls = []

            async def poll_fn(sw):
                polls.append(sw.id)
                return snap()

            sw = SwitchCfg(id="a", name="a", host="192.0.2.1", site_id="s", snmp=SnmpCreds(community="x"))

            class Cfg:
                max_parallel_polls, poll_interval_s, refresh_on_view_s, disabled = 2, 900, 60, {}
                def switch(self, _): return sw
                def all_switches(self): return [sw]

            with tempfile.TemporaryDirectory() as tmp:
                store = Store(str(Path(tmp) / "db"))
                store.save_ok("a", time.time() - 30, snap())
                poller = Poller(Cfg(), store, poll_fn)
                self.assertFalse((await poller.view("a"))[1])
                self.assertTrue((await poller.view("a", 10))[1])
                await asyncio.gather(*poller._running)
                self.assertFalse((await poller.view("a", 10))[1])
                self.assertEqual(polls, ["a"])
        asyncio.run(run())


class SharedSwitchTest(unittest.TestCase):
    def test_vlan_pages_list_it_in_every_site_it_is_shown_in(self):
        core = SwitchCfg(id="c", name="Core", host="192.0.2.1", site_id="a", also=("b",),
                         snmp=SnmpCreds(community="x"))

        class Cfg:
            sites = [SiteCfg(id="a", name="A", switches=[core]), SiteCfg(id="b", name="B")]
            disabled = {}

        rows = {"c": {"snapshot": snap(untagged=[10])}}
        self.assertEqual(vlans.overview(Cfg, rows)["vlans"][1]["sites"]["b"]["ports"], 1)
        self.assertEqual([len(s["switches"]) for s in vlans.trace(Cfg, rows, 10)["sites"]], [1, 1])


class PortFieldsTest(unittest.TestCase):
    def test_aggregation_errors_and_poe_budget(self):
        walk = {oid: {} for oid in snmp.COLUMNS}
        walk[snmp.IF_TYPE] = {"1": 6, "2": 6}
        walk[snmp.IF_NAME] = {"1": b"0/1", "2": b"0/2", "770": b"lag 1"}
        walk[snmp.LAG_ATTACHED] = {"1": 770, "2": 2}
        walk[snmp.IF_IN_ERRORS] = {"1": 5, "2": 0}
        walk[snmp.PETH_MAIN_POWER], walk[snmp.PETH_MAIN_USED] = {"1": 480}, {"1": 33}
        sw = SwitchCfg(id="a", name="a", host="192.0.2.1", site_id="s", snmp=SnmpCreds(community="x"))
        result = snmp.build_snapshot(sw, {}, walk, 1)
        first, second = result["ports"]
        self.assertEqual((first["lag"], first["errors"]), ("lag 1", [5, 0]))
        self.assertNotIn("lag", second)
        self.assertNotIn("errors", second)
        self.assertEqual(result["poe_budget"], {"total": 480, "used": 33})
        # spanning tree's root port is the aggregation: each member says so
        own, other = b"\x80\x00" + bytes(6), b"\x10\x00" + bytes(6)
        walk[snmp.NETGEAR_CIST], walk[snmp.NETGEAR_STP_STATE], walk[snmp.STP_DESIGNATED] = {"3.0": own}, {"770": 3}, {"770": other}
        first, second = snmp.build_snapshot(sw, {}, walk, 1)["ports"]
        self.assertTrue(first["stpx"]["root_port"])
        self.assertNotIn("stpx", second)

    def test_layout_key_is_the_same_in_any_order(self):
        self.assertEqual(topology.layout_key(["b", "a", "b", ""]), topology.layout_key(["a", "b"]))


class AckTest(unittest.TestCase):
    def test_an_acknowledged_problem_is_quiet_until_it_goes_and_comes_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp) / "db"))
            broken = {**snap(), "health": {"problems": ["Fan 1: failed"]}}
            open_ones = lambda: (store.status_all()["a"]["summary"]["problems"],
                                 store.snapshots_all()["a"]["snapshot"]["health"]["problems"])
            store.save_ok("a", 1, broken)
            store.ack_set("a", "Fan 1: failed", "demo", 2)
            self.assertEqual(open_ones(), ([], []))
            self.assertEqual(store.get("a")["snapshot"]["health"]["problems"], ["Fan 1: failed"])   # still shown there
            store.save_ok("a", 3, broken)
            self.assertEqual(open_ones(), ([], []))
            store.save_ok("a", 4, {**snap(), "health": {"problems": []}})
            store.save_ok("a", 5, broken)
            self.assertEqual(open_ones(), (["Fan 1: failed"], ["Fan 1: failed"]))


if __name__ == "__main__":
    unittest.main()
