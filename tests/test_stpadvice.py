"""Spanning tree advice: read only, administrators only."""
import unittest

from switch_overview import config, stpadvice

from . import test_access as ta
from .test_topology import port, snap


def ring(n_switches=4):
    names = ["core", "two", "three", "four"][:n_switches]
    return config.parse({"sites": [{"name": "A", "switches": [{"name": n, "host": f"192.0.2.{i + 1}"} for i, n in enumerate(names)]}]})


def row(name, priority, root, *ports):
    s = snap(name, *ports)
    s["snapshot"]["rstp"] = {"priority": priority, "root": root}
    return s


def star(core_prio=32768, root="core", blocked=False):
    """core linked to two, three, four."""
    p = lambda n, nb, pid, **kw: {**port(n, [], nb, pid), **kw}
    return {
        "core": row("core", core_prio, root == "core", p(1, "two", "0/1"), p(2, "three", "0/1"), p(3, "four", "0/1")),
        "two": row("two", 32768, root == "two", p(1, "core", "0/1")),
        "three": row("three", 32768, root == "three", p(1, "core", "0/2")),
        "four": row("four", 32768, root == "four", p(1, "core", "0/3", **({"stp": "blocked"} if blocked else {}))),
    }


def titles(result):
    return [a["title"] for a in result["advice"]]


class AdviceTest(unittest.TestCase):
    def test_all_equal_and_no_backup(self):
        result = stpadvice.advise(ring(), star())
        self.assertIn("All switches have the same priority", titles(result))
        self.assertIn("No backup root", titles(result))
        self.assertEqual(result["advice"][0]["level"], "warn")

    def test_root_that_is_not_the_core(self):
        result = stpadvice.advise(ring(), star(core_prio=4096, root="two"))
        found = next(a for a in result["advice"] if a["title"] == "The root is not the best connected switch")
        self.assertEqual([s["name"] for s in found["switches"]], ["two", "core"])
        self.assertIn("priority 0 ", found["text"])

    def test_a_good_setup_has_nothing_to_say(self):
        rows = star(core_prio=4096, root="core")
        rows["two"]["snapshot"]["rstp"]["priority"] = 8192
        self.assertEqual(stpadvice.advise(ring(), rows)["advice"], [])

    def test_several_roots_and_blocked_links(self):
        rows = star(core_prio=4096, root="core", blocked=True)
        rows["two"]["snapshot"]["rstp"].update(priority=8192, root=True)
        result = stpadvice.advise(ring(), rows)
        self.assertIn("Several roots in one linked network", titles(result))
        self.assertIn("A link is blocked by spanning tree", titles(result))
        blocked = next(a for a in result["advice"] if "blocked" in a["title"])
        self.assertEqual(blocked["level"], "info")                       # the same speed: only a note

    def test_a_faster_blocked_link(self):
        rows = star(core_prio=4096, root="core")
        rows["two"]["snapshot"]["rstp"]["priority"] = 8192
        rows["core"]["snapshot"]["ports"][2].update(stp="blocked", speed=10000)         # core port 3 to "four" is 10G, blocked
        rows["four"]["snapshot"]["ports"][0]["speed"] = 10000
        rows["four"]["snapshot"]["ports"].append({**port(2, [], None), "speed": 1000})
        rows["core"]["snapshot"]["ports"].append({**port(4, [], "four", "0/2"), "speed": 1000})
        rows["four"]["snapshot"]["ports"][1]["neighbors"] = [{"sys_name": "core", "port_id": "0/4"}]
        result = stpadvice.advise(ring(), rows)
        self.assertIn("A faster link is blocked", titles(result))

    def test_no_data_and_disabled_switches(self):
        rows = {k: snap(k, *v["snapshot"]["ports"]) for k, v in star().items()}          # no "rstp" at all
        result = stpadvice.advise(ring(), rows)
        self.assertEqual(titles(result), ["No spanning tree data yet"])
        self.assertEqual(stpadvice.advise(ring(), {})["advice"], [])


def chain(priorities, links):
    """priorities: {name: priority}; links: pairs of names. The lowest priority is the root."""
    ids = list(priorities)
    cfg = config.parse({"sites": [{"name": "A", "switches": [{"name": n, "host": f"192.0.2.{i + 1}"} for i, n in enumerate(ids)]}]})
    ports = {n: [] for n in ids}
    for a, b in links:
        na, nb = len(ports[a]) + 1, len(ports[b]) + 1
        ports[a].append(port(na, [], b, f"0/{nb}"))
        ports[b].append(port(nb, [], a, f"0/{na}"))
    root = min(ids, key=lambda n: priorities[n])
    return stpadvice.advise(cfg, {n: row(n, priorities[n], n == root, *ports[n]) for n in ids})


class PlanTest(unittest.TestCase):
    LINKS = [("core", "back"), ("core", "dist"), ("dist", "one"), ("dist", "two"), ("two", "behind")]

    def plan(self, **priorities):
        base = dict(core=0, back=8192, dist=16384, one=32768, two=32768, behind=36864)
        result = chain({**base, **priorities}, self.LINKS)
        return {s["name"]: s for s in result["plan"][0]["switches"]}

    def test_a_configured_network_needs_no_change(self):
        got = self.plan(two=28672, behind=32768)
        self.assertEqual({n: s["role"] for n, s in got.items()},
                         {"core": "core", "back": "backup", "dist": "distribution", "one": "access", "two": "distribution", "behind": "access"})
        self.assertEqual([s["recommended"] for s in got.values()], [None] * 6)
        self.assertFalse(any(s["suggested"] for s in got.values()))
        self.assertIsNone(self.plan(core=4096)["core"]["recommended"])                  # clearly the lowest is enough

    def test_access_behind_access_steps_up(self):
        links = [("core", "back"), ("core", "a"), ("a", "b"), ("b", "c")]
        result = chain(dict(core=0, back=8192, a=32768, b=32768, c=32768), links)
        got = {s["name"]: (s["role"], s["recommended"], s["depth"]) for s in result["plan"][0]["switches"]}
        self.assertEqual((got["a"], got["b"], got["c"]), (("access", None, 1), ("access", 36864, 2), ("access", 40960, 3)))

    def test_nothing_set_is_suggested(self):
        got = self.plan(**dict.fromkeys(["core", "back", "dist", "one", "two", "behind"], 32768))
        core = next(s for s in got.values() if s["role"] == "core")
        backup = next(s for s in got.values() if s["role"] == "backup")
        self.assertEqual((core["name"], core["recommended"], core["suggested"]), ("dist", 0, True))
        self.assertEqual((backup["recommended"], backup["suggested"]), (8192, True))

    def test_distribution_outside_its_range_and_a_tie(self):
        self.assertEqual(self.plan(dist=4096)["dist"]["role"], "backup")                 # the next lowest is the backup
        self.assertEqual(self.plan(dist=32768)["dist"]["recommended"], 16384)
        self.assertEqual(self.plan(back=0)["core"]["recommended"], 0)                    # a tie is not right

    def test_long_chain_and_routers_left_out(self):
        names = [f"s{i}" for i in range(9)]
        links = list(zip(names, names[1:]))
        result = chain({n: (0 if n == "s0" else 32768) for n in names}, links)
        self.assertEqual(result["plan"][0]["diameter"], 9)
        self.assertIn("A long chain of switches", titles(result))
        self.assertNotIn("A long chain of switches", titles(chain(dict(core=0, back=8192, dist=16384), [("core", "back"), ("core", "dist")])))


class ApiTest(unittest.TestCase):
    setUp = ta.AccessTest.setUp
    grant = ta.AccessTest.grant

    def test_administrators_only(self):
        self.assertEqual(self.vera.get("/api/stp").status_code, 403)
        r = self.boss.get("/api/stp")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("advice", r.json())
        self.assertIn("note", r.json())

    def test_a_warning_can_be_ignored_and_shown_again(self):
        sid = self.cfg.all_switches()[0].id
        body = {"kind": "priority", "switch_id": sid, "note": "lab"}
        self.assertEqual(self.vera.post("/api/stp/ignore", json=body).status_code, 403)
        self.assertEqual(self.boss.post("/api/stp/ignore", json={**body, "kind": "other"}).status_code, 404)
        r = self.boss.post("/api/stp/ignore", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([(i["switch_id"], i["note"]) for i in self.boss.get("/api/stp").json()["ignored"]], [(sid, "lab")])
        self.boss.post("/api/stp/ignore", json={**body, "ignore": False})
        self.assertEqual(self.boss.get("/api/stp").json()["ignored"], [])


def client(n, **stpx):
    return {"port": n, "name": f"0/{n}", "oper": "up", "admin": "up", "stp": "forwarding", "neighbors": [], "stpx": stpx}


GOOD = {"edge": True, "root_guard": True, "tcn_guard": True, "bpdu": 0}


class IgnoreTest(unittest.TestCase):
    def test_stored_values(self):
        self.assertEqual(stpadvice.ignored({}), {})
        self.assertEqual(stpadvice.ignored({stpadvice.IGNORED: "nonsense"}), {})


class ClientPortTest(unittest.TestCase):
    def advice(self, *ports, wanted=frozenset(stpadvice.PROFILE)):
        rows = {"one": {"snapshot": {"sys": {"name": "one"}, "ports": list(ports), "rstp": {"priority": 32768, "root": True}}}}
        cfg = config.parse({"sites": [{"name": "A", "switches": [{"name": "one", "host": "192.0.2.1"}, {"name": "two", "host": "192.0.2.2"}]}]})
        # "switch: ports" per advice, as the page shows them
        return {a["title"]: " ".join(f"{w['name']}: {', '.join(map(str, w['ports']))}" for w in a.get("ports", []))
                for a in stpadvice.advise(cfg, rows, wanted)["advice"]}

    def test_an_empty_baseline_checks_no_setting(self):
        bad = {**GOOD, "root_guard": False, "tcn_guard": False, "bpdu_guard": False, "auto_edge": False}
        self.assertEqual(self.advice(client(1, **bad), wanted=frozenset()), {})
        self.assertIn("Client ports with BPDU Filter on", self.advice(client(1, **{**GOOD, "bpdu_filter": True}), wanted=frozenset()))

    def test_good_client_ports_say_nothing(self):
        self.assertEqual(self.advice(client(1, **GOOD), client(2, **GOOD)), {})

    def test_each_rule(self):
        found = self.advice(client(1, **{**GOOD, "edge": False}), client(2, **{**GOOD, "bpdu": 7}),
                            client(3, **{**GOOD, "root_guard": False}), client(4, **{**GOOD, "tcn_guard": False}))
        self.assertEqual(len(found), 4)
        self.assertIn("one: 1", found["Client ports that are not acting as edge ports"])
        self.assertIn("one: 2", found["Client ports that received spanning tree messages"])
        self.assertIn("one: 3", found["Client ports without Root Guard"])
        self.assertIn("one: 4", found["Client ports without TCN Guard"])

    def test_new_rules(self):
        import time
        edge = {**GOOD, "admin_edge": True}
        found = self.advice(client(1, **{**edge, "bpdu_guard": False}), client(2, **{**GOOD, "auto_edge": False}),
                            client(3, **{**GOOD, "bpdu_filter": True}), client(4, **{**GOOD, "bpdu": 9, "bpdu_at": time.time() - 3600}),
                            client(5, **{**GOOD, "bpdu": 9, "bpdu_at": time.time() - 30 * 86400}))
        self.assertIn("one: 1", found["Edge client ports without BPDU Guard"])
        self.assertIn("one: 2", found["Client ports with Auto Edge off"])
        self.assertIn("one: 3", found["Client ports with BPDU Filter on"])
        self.assertIn("one: 4", found["Spanning tree messages keep arriving on client ports"])
        self.assertIn("one: 5", found["Client ports that received spanning tree messages"])

    def test_shut_ports_links_and_unread_switches_are_left_out(self):
        link = {**client(1, **{**GOOD, "edge": False}), "neighbors": [{"address": "192.0.2.2"}]}
        member = {**client(2, **{**GOOD, "root_guard": False}), "lag": "lag 1"}
        shut = {**client(3, **{**GOOD, "tcn_guard": False}), "admin": "down", "oper": "down"}
        self.assertEqual(self.advice(link, member, shut), {})
        self.assertEqual(self.advice({"port": 1, "oper": "up", "admin": "up", "neighbors": []}), {})

    def test_unused_port_is_enabled_without_link(self):
        idle = {**client(5, **GOOD), "oper": "down", "stp": None}
        self.assertIn("one: 5", self.advice(client(1, **GOOD), idle)["Unused ports that are not shut down"])


class StpColumnsTest(unittest.TestCase):
    def test_per_port_values(self):
        from switch_overview import snmp
        w = {snmp.STP_OPER_EDGE: {"7": 1}, snmp.STP_ADMIN_EDGE: {"7": 2}, snmp.STP_COST: {"7": 20000, "8": 0},
             snmp.STP_ROOT_GUARD: {"7": 1}, snmp.STP_TCN_GUARD: {"7": 2}, snmp.STP_BPDU_COLUMNS[1]: {"7": 6}, snmp.STP_BPDU_COLUMNS[0]: {"7": 3},
             snmp.STP_BPDU_GUARD: {"7": 2}, snmp.STP_BPDU_FILTER: {"7": 1}, snmp.STP_AUTO_EDGE: {"7": 2}, snmp.STP_LOOP_GUARD: {"7": 2}}
        self.assertEqual(snmp.stp_port(w, 7), {"edge": True, "admin_edge": False, "root_guard": True, "tcn_guard": False,
                                               "cost": 20000, "bpdu": 9, "bpdu_guard": False, "bpdu_filter": True,
                                               "auto_edge": False, "loop_guard": False})
        self.assertIsNone(snmp.stp_port(w, 9))
        self.assertIsNone(snmp.stp_port(w, 8))
        self.assertEqual(snmp.STP_STATES[4], "disabled")
        self.assertEqual(snmp.STP_STATES[6], "not participating")


class RootPortTest(unittest.TestCase):
    def test_root_port_is_inferred_from_the_designated_bridge(self):
        from switch_overview import snmp
        own, other = b"\x80\x00\x00\x11\x22\x33\x44\x55", b"\x10\x00\x00\xaa\xbb\xcc\xdd\xee"
        w = {snmp.NETGEAR_CIST: {"3.0": own}, snmp.NETGEAR_STP_STATE: {"1": 3, "2": 3, "3": 1, "4": 3},
             snmp.STP_DESIGNATED: {"1": other, "2": own, "3": other, "4": b"\x00" * 8}, snmp.STP_ROOT_GUARD: {"1": 1, "2": 1, "3": 1, "4": 1}}
        got = {i: (snmp.stp_port(w, i) or {}).get("root_port") for i in (1, 2, 3, 4)}
        self.assertEqual(got, {1: True, 2: None, 3: None, 4: None})       # own bridge, discarding port, empty id: not the root port

    def test_advice_for_root_guard_on_the_root_port(self):
        rows = star(core_prio=4096, root="core")
        rows["two"]["snapshot"]["rstp"]["priority"] = 8192
        rows["two"]["snapshot"]["ports"][0]["stpx"] = {"root_port": True, "root_guard": True}
        found = [a for a in stpadvice.advise(ring(), rows)["advice"] if a["title"] == "Root Guard on the root port"]
        self.assertEqual([(w["name"], w["ports"]) for w in found[0]["ports"]], [("two", [1])])
        rows["two"]["snapshot"]["ports"][0]["stpx"]["root_guard"] = False
        self.assertEqual([a for a in stpadvice.advise(ring(), rows)["advice"] if a["title"] == "Root Guard on the root port"], [])


class BpduRiseTest(unittest.TestCase):
    def test_rise_is_marked_and_kept_until_the_counter_resets(self):
        from switch_overview import history
        snap = lambda n, **kw: {"ports": [{"port": 1, "stpx": {"bpdu": n, **kw}}]}
        new = snap(5)
        history.bpdu_rises(snap(3), new, 100.0)
        self.assertEqual(new["ports"][0]["stpx"]["bpdu_at"], 100.0)
        same = snap(5)
        history.bpdu_rises(new, same, 200.0)                       # standing still: the old time stays
        self.assertEqual(same["ports"][0]["stpx"]["bpdu_at"], 100.0)
        reset = snap(1)
        history.bpdu_rises(same, reset, 300.0)                     # counter fell: starts again
        self.assertNotIn("bpdu_at", reset["ports"][0]["stpx"])
        first = snap(9)
        history.bpdu_rises(None, first, 400.0)                     # nothing to compare with
        self.assertNotIn("bpdu_at", first["ports"][0]["stpx"])

    def test_store_keeps_the_time_of_the_last_rise(self):
        from switch_overview.store import Store
        store = Store(":memory:")
        snap = lambda n: {"model": "m", "sys": {}, "ports": [{"port": 1, "stpx": {"bpdu": n}}]}
        for when, n in ((10.0, 1), (20.0, 4), (30.0, 4)):
            store.save_ok("one", when, snap(n))
        self.assertEqual(store.get("one")["snapshot"]["ports"][0]["stpx"], {"bpdu": 4, "bpdu_at": 20.0})


if __name__ == "__main__":
    unittest.main()
