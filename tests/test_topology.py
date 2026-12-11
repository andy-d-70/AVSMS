"""Topology map data and saved layouts (no network)."""
import copy
import json
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from switch_overview import auth, config, topology
from switch_overview.store import Store
from switch_overview.web import create_app

from .test_web import PW, grant, make_cfg


def port(n, tagged=(), neighbor=None, port_id=None, untagged=(1,)):
    return {"port": n, "name": f"0/{n}", "oper": "up", "speed": 1000, "untagged": list(untagged),
            "tagged": list(tagged), "media": "copper",
            "lldp": {"sys_name": neighbor, "port_id": port_id} if neighbor else None}


def snap(name, *ports):
    return {"snapshot": {"model": "m", "sys": {"name": name}, "vlans": {"10": "Audio"}, "ports": list(ports)}}


CFG = {"sites": [{"name": "A", "switches": [{"name": "one", "host": "192.0.2.1"}, {"name": "two", "host": "192.0.2.2"}]},
                 {"name": "B", "switches": [{"name": "three", "host": "192.0.2.3"}]}]}


class BuildTest(unittest.TestCase):
    def test_links_devices_and_mismatch(self):
        rows = {"one": snap("one", port(1, [10], "two", "0/6"), port(2, [10], "two", "0/5"),
                            port(3, [], "mixer")),
                "two": snap("two", port(5, [10], "one", "0/2"), port(6, [20], "one", "0/1"),
                            port(7, [10], "three", "0/1")),
                "three": {"snapshot": None, "error": "timeout"}}
        data = topology.build(config.parse(CFG), rows)
        links = {(l["a"], l["a_port"], l["b"], l["b_port"]): l["mismatch"] for l in data["links"]}
        # "three" never answered, so it has no sysName and cannot be matched by name
        self.assertEqual(links, {("one", 1, "two", 6): True, ("one", 2, "two", 5): False})
        self.assertEqual([d["name"] for d in data["devices"]], ["mixer", "three"])
        self.assertEqual([n["state"] for n in data["nodes"]], ["ok", "ok", "bad"])

    def test_several_neighbors_and_blocked_links(self):
        shared = {**port(3), "stp": "forwarding",
                  "neighbors": [{"sys_name": "two"}, {"sys_name": "desk"}, {"sys_name": "mixer"}]}
        rows = {"one": snap("one", port(1, [10], "two", "0/5"), {**port(2, [10], "two", "0/6"), "stp": "blocked"}, shared),
                "two": snap("two", port(5, [10], "one", "0/1"), port(6, [10], "one", "0/2"))}
        data = topology.build(config.parse(CFG), rows)
        links = {l["a_port"]: l["blocked"] for l in data["links"]}
        self.assertEqual(links, {1: False, 2: True, 3: False})
        self.assertEqual([(d["id"], d["name"]) for d in data["devices"]],
                         [("dev:one:3", "desk"), ("dev:one:3:1", "mixer")])

    def test_diff_of_the_ends_and_where_spanning_tree_blocks(self):
        rows = {"one": snap("one", port(1, [10, 30], "two", "0/6", untagged=(1,)), {**port(2, [10], "two", "0/5"), "stp": "blocked"}),
                "two": snap("two", port(6, [10, 20], "one", "0/1", untagged=(1,)), port(5, [10], "one", "0/2"))}
        data = topology.build(config.parse(CFG), rows)
        first, second = sorted(data["links"], key=lambda l: l["a_port"])
        self.assertEqual(first["diff"], [{"vlan": 20, "a": "none", "b": "tagged"}, {"vlan": 30, "a": "tagged", "b": "none"}])
        self.assertTrue(first["mismatch"])
        self.assertEqual((first["blocked"], first["blocked_at"]), (False, []))
        self.assertEqual((second["diff"], second["mismatch"]), ([], False))
        self.assertEqual(second["blocked_at"], [{"switch": "one", "port": 2}])
        # untagged on one end, tagged on the other
        rows["two"] = snap("two", port(6, [1], "one", "0/1", untagged=(10,)), port(5, [10], "one", "0/2"))
        diff = {d["vlan"]: (d["a"], d["b"]) for d in topology.build(config.parse(CFG), rows)["links"][0]["diff"]}
        self.assertEqual(diff[1], ("untagged", "tagged"))
        self.assertEqual(diff[10], ("tagged", "untagged"))

    def test_chosen_sites_bring_the_cores_that_join_them(self):
        cfg = config.parse({"sites": [{"name": "A", "switches": [{"name": "one", "host": "192.0.2.1"}]},
                                      {"name": "B", "switches": [{"name": "three", "host": "192.0.2.3"}]},
                                      {"name": "C", "switches": [{"name": "core", "host": "192.0.2.9"}, {"name": "leaf", "host": "192.0.2.8"}]}]})
        rows = {"one": snap("one", port(1, [], "core", "0/1")), "three": snap("three", port(1, [], "core", "0/2")),
                "core": snap("core", port(1, [], "one", "0/1"), port(2, [], "three", "0/1"), port(3, [], "leaf", "0/1")),
                "leaf": snap("leaf", port(1, [], "core", "0/3"))}
        data = topology.build(cfg, rows, ["a", "b"])
        self.assertEqual({n["id"] for n in data["nodes"] if n.get("spine")}, {"core"})       # not the leaf of the other site
        self.assertTrue(all(n["external"] for n in data["nodes"] if n.get("spine")))
        self.assertFalse(any(n.get("spine") for n in topology.build(cfg, rows)["nodes"]))     # all sites: nothing is dimmed

    def test_the_diff_leaves_out_what_the_user_may_not_see(self):
        from switch_overview import vlanrules
        rows = {"one": snap("one", port(1, [10, 30], "two", "0/6")), "two": snap("two", port(6, [10, 20], "one", "0/1"))}
        allowed = vlanrules.parse("1, 10, 20")
        for row in rows.values():
            vlanrules.limit_snapshot(row["snapshot"], allowed)
        link = topology.build(config.parse(CFG), rows)["links"][0]
        self.assertEqual([d["vlan"] for d in link["diff"]], [20])

    def test_site_scope_marks_the_others(self):
        rows = {"one": snap("one", port(1, [], "three", "0/9")), "three": snap("three", port(9, [], "one", "0/1"))}
        data = topology.build(config.parse(CFG), rows, "b")
        marks = {n["id"]: n["external"] for n in data["nodes"]}
        self.assertEqual((marks["one"], marks["three"], marks["two"]), (True, False, True))      # all are drawn
        self.assertEqual(len(data["links"]), 1)


SPINE = {"sites": [
    {"name": "A", "switches": [{"name": "one", "host": "192.0.2.1"}]},
    {"name": "B", "switches": [{"name": "two", "host": "192.0.2.2"}]},
    {"name": "Core", "switches": [{"name": "core-a", "host": "198.51.100.1"}, {"name": "core-b", "host": "198.51.100.2"},
                                  {"name": "far-edge", "host": "198.51.100.3"}]}]}


def spine_rows():
    """one and two reach each other only through the redundant cores; far-edge hangs off core-a alone."""
    def row(name, *ports):
        r = snap(name, *ports)
        r["snapshot"]["model"] = f"secret-model-{name}"
        return r
    return {"one": row("one", port(1, [10], "core-a", "0/1"), port(2, [10], "core-b", "0/1")),
            "two": row("two", port(1, [10], "core-a", "0/2"), port(2, [10], "core-b", "0/2")),
            "core-a": row("core-a", port(1, [10, 777], "one", "0/1"), port(2, [10, 777], "two", "0/1"), port(3, [], "far-edge", "0/1")),
            "core-b": row("core-b", port(1, [10], "one", "0/2"), port(2, [10], "two", "0/2")),
            "far-edge": row("far-edge", port(1, [777], "core-a", "0/3"))}


class SpineTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.parse(SPINE)
        self.rows = spine_rows()
        self.visible = {"one", "two"}
        self.links = topology.build(self.cfg, self.rows)["links"]

    def test_the_cores_that_join_the_visible_switches_and_not_a_leaf(self):
        self.assertEqual(topology.needed_spine(self.cfg, self.visible, self.links), {"core-a", "core-b"})

    def test_nothing_is_needed_when_the_visible_switches_are_linked_or_alone(self):
        self.assertEqual(topology.needed_spine(self.cfg, {"one"}, self.links), set())
        self.assertEqual(topology.needed_spine(self.cfg, {"one", "two", "core-a", "core-b"}, self.links), set())

    def test_a_disabled_core_is_not_used(self):
        cfg = config.parse({**SPINE, "disabled": ["core-b"]}) if False else self.cfg
        cfg.disabled = {"core-a"}
        self.assertEqual(topology.needed_spine(cfg, self.visible, self.links), {"core-b"})

    def test_bare_nodes_tell_the_name_and_the_links_only(self):
        from switch_overview import access
        seen = access.view(self.cfg, {"sites": {"a", "b"}, "admin": False})
        visible_rows = access.rows_for(self.cfg, seen, copy.deepcopy(self.rows))
        data = topology.build(seen, visible_rows, [])
        self.assertEqual({n["id"] for n in data["nodes"]}, {"one", "two"})
        topology.add_spine(data, self.cfg, seen, visible_rows, copy.deepcopy(self.rows), [])
        bare = {n["id"]: n for n in data["nodes"] if n.get("bare")}
        self.assertEqual(sorted(bare), ["core-a", "core-b"])
        self.assertEqual(sorted(tuple(sorted((l["a"], l["b"]))) for l in data["links"]),
                         [("core-a", "one"), ("core-a", "two"), ("core-b", "one"), ("core-b", "two")])
        text = json.dumps(data)
        for secret in ("198.51.100", "secret-model-core", "777", "far-edge"):
            self.assertNotIn(secret, text)
        for node in bare.values():
            self.assertEqual((node["host"], node["model"], node["vlans"], node["state"], node["problems"]), ("", "", [], "none", []))
        for link in data["links"]:                          # only the port of the visible end is told
            self.assertTrue((link["a_port"] is None) != (link["b_port"] is None))

    def test_site_map_marks_them_external(self):
        from switch_overview import access
        seen = access.view(self.cfg, {"sites": {"a", "b"}, "admin": False})
        visible_rows = access.rows_for(self.cfg, seen, copy.deepcopy(self.rows))
        data = topology.build(seen, visible_rows, ["a"])
        topology.add_spine(data, self.cfg, seen, visible_rows, copy.deepcopy(self.rows), ["a"])
        self.assertTrue(all(n["external"] for n in data["nodes"] if n.get("bare")))

    def test_an_administrator_gets_the_real_map(self):
        from switch_overview import access
        seen = access.view(self.cfg, {"sites": None, "admin": True})
        data = topology.build(seen, self.rows, [])
        topology.add_spine(data, self.cfg, seen, self.rows, self.rows, [])
        self.assertFalse(any(n.get("bare") for n in data["nodes"]))


class LayoutTest(unittest.TestCase):
    def test_save_and_permissions(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg, _ = make_cfg(tmp.name)
        auth.set_htpasswd_user(os.path.join(tmp.name, "htpasswd"), "bob", PW, rounds=4)
        client = TestClient(create_app(cfg), base_url="http://testserver", client=("192.0.2.50", 1))
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        self.assertEqual(client.get("/api/topology").status_code, 401)
        grant(cfg, "alice")                          # a viewer who sees Site A
        grant(cfg, "bob")
        client.post("/api/login", json={"username": "alice", "password": PW})
        body = {"site": "", "positions": {"sw-1": [10, 20]}, "view": [0, 0, 900, 500], "devices": True, "speed": True, "vlan": 10}
        for bad in ({**body, "view": [0, 0, 1]}, {**body, "positions": {"x": [1e9, 0]}}, {**body, "vlan": 5000}):
            self.assertEqual(client.post("/api/layout", json=bad).status_code, 422, bad)
        self.assertEqual(client.post("/api/layout", json={**body, "site": "nope"}).status_code, 404)
        self.assertEqual(client.post("/api/layout", json=body).status_code, 200)
        data = client.get("/api/topology").json()
        self.assertEqual((data["layout"]["positions"], data["layout"]["vlan"]), ({"sw-1": [10.0, 20.0]}, 10))
        self.assertIsNone(client.get("/api/topology?site=site-a").json()["layout"])
        self.assertTrue(data["layout"]["speed"])
        self.assertNotIn("community", str(data))
        self.assertTrue(data["layout_own"])
        other = TestClient(client.app, base_url="http://testserver", client=("192.0.2.50", 1))
        other.post("/api/login", json={"username": "bob", "password": PW})
        self.assertIsNone(other.get("/api/topology").json()["layout"])                # alice's view only
        client.delete("/api/layout")
        self.assertIsNone(client.get("/api/topology").json()["layout"])
        # a view saved for everyone by an older version: the default, removed by administrators only
        store = Store(cfg.database)
        self.addCleanup(store.close)
        store.layout_set("", {k: v for k, v in body.items() if k != "site"})
        client.delete("/api/layout")                                                  # viewer: stays
        self.assertFalse(client.get("/api/topology").json()["layout_own"])
        self.assertIsNotNone(client.get("/api/topology").json()["layout"])
        cfg.admins = ("alice",)
        client.delete("/api/layout")
        self.assertIsNone(client.get("/api/topology").json()["layout"])


if __name__ == "__main__":
    unittest.main()
