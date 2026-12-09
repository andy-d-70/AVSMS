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
        self.assertIn("4096", found["text"])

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


class ApiTest(unittest.TestCase):
    setUp = ta.AccessTest.setUp
    grant = ta.AccessTest.grant

    def test_administrators_only(self):
        self.assertEqual(self.vera.get("/api/stp").status_code, 403)
        r = self.boss.get("/api/stp")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("advice", r.json())
        self.assertIn("note", r.json())


if __name__ == "__main__":
    unittest.main()
