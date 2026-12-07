"""Topology map data and saved layouts (no network)."""
import tempfile
import unittest

from fastapi.testclient import TestClient

from switch_overview import config, topology
from switch_overview.web import create_app

from .test_web import PW, make_cfg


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

    def test_site_scope_marks_the_others(self):
        rows = {"one": snap("one", port(1, [], "three", "0/9")), "three": snap("three", port(9, [], "one", "0/1"))}
        data = topology.build(config.parse(CFG), rows, "b")
        marks = {n["id"]: n["external"] for n in data["nodes"]}
        self.assertEqual((marks["one"], marks["three"], marks["two"]), (True, False, True))      # all are drawn
        self.assertEqual(len(data["links"]), 1)


class LayoutTest(unittest.TestCase):
    def test_save_and_permissions(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg, _ = make_cfg(tmp.name)
        client = TestClient(create_app(cfg), base_url="http://testserver", client=("192.0.2.50", 1))
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        self.assertEqual(client.get("/api/topology").status_code, 401)
        client.post("/api/login", json={"username": "alice", "password": PW})
        body = {"site": "", "positions": {"sw-1": [10, 20]}, "view": [0, 0, 900, 500], "devices": True, "speed": True, "vlan": 10}
        self.assertEqual(client.post("/api/layout", json=body).status_code, 403)       # viewer
        cfg.admins = ("alice",)
        for bad in ({**body, "view": [0, 0, 1]}, {**body, "positions": {"x": [1e9, 0]}}, {**body, "vlan": 5000}):
            self.assertEqual(client.post("/api/layout", json=bad).status_code, 422, bad)
        self.assertEqual(client.post("/api/layout", json={**body, "site": "nope"}).status_code, 404)
        self.assertEqual(client.post("/api/layout", json=body).status_code, 200)
        data = client.get("/api/topology").json()
        self.assertEqual((data["layout"]["positions"], data["layout"]["vlan"]), ({"sw-1": [10.0, 20.0]}, 10))
        self.assertIsNone(client.get("/api/topology?site=site-a").json()["layout"])
        self.assertTrue(data["layout"]["speed"])
        self.assertNotIn("community", str(data))
        client.delete("/api/layout")
        self.assertIsNone(client.get("/api/topology").json()["layout"])


if __name__ == "__main__":
    unittest.main()
