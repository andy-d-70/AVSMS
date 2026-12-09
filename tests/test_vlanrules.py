"""Notes on VLANs and the list of VLANs a user may see: enforced on the server, on every route (no network)."""
import json
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from switch_overview import auth, config, demo, vlanrules
from switch_overview.web import create_app

from .test_web import PW

HIDDEN = ("hidden-vlan-name", "3333", "secret-note")


async def poll(sw):
    snap = await demo.poll_switch(sw)
    for port in snap["ports"]:
        port.update(alias="", neighbors=[], tagged=[], untagged=[1], pvid=1)
    snap["vlans"] = {"1": "default", "20": "av", "3333": "hidden-vlan-name"}
    snap["ports"][0].update(untagged=[20], tagged=[1, 3333], pvid=20)
    snap["ports"][1].update(untagged=[3333], tagged=[], pvid=3333)
    return snap


class ParseTest(unittest.TestCase):
    def test_parse_and_write(self):
        self.assertIsNone(vlanrules.parse(""))
        self.assertIsNone(vlanrules.parse("  "))
        found = vlanrules.parse("1, 10-20, 100 - 120;4094")
        self.assertEqual((len(found), 1 in found, 2022 in found, 2023 in found, 3025 in found, 4094 in found), (1 + 23 + 51 + 1, True, True, False, True, True))
        self.assertEqual(vlanrules.spec_of(found), "1, 10-20, 100-120, 4094")
        for bad in ("0", "4095", "5-3", "a", "1,,x", "1-2-3", "-5", "1" * 201):
            with self.assertRaises(ValueError, msg=bad):
                vlanrules.parse(bad)

    def test_limit_functions(self):
        allowed = frozenset({1, 20})
        snap = {"vlans": {"1": "a", "3333": "b"}, "ports": [{"untagged": [20], "tagged": [1, 3333, 3334], "pvid": 3333}]}
        vlanrules.limit_snapshot(snap, allowed)
        self.assertEqual(snap, {"vlans": {"1": "a"}, "ports": [{"untagged": [20], "tagged": [1], "pvid": None, "vlans_hidden": 2}]})
        self.assertEqual(vlanrules.limit_map({"1": "x", "9": "y"}, allowed), {"1": "x"})
        self.assertEqual(vlanrules.limit_map({"1": "x", "9": "y"}, None), {"1": "x", "9": "y"})
        changes = [{"what": "untagged VLAN: 1 → 20"}, {"what": "untagged VLAN: 1 → 3333"}, {"what": "VLAN 3333 added x"},
                   {"what": "VLAN 5 renamed: “a” → “b”"}, {"what": "speed 1000 → 100"}]
        self.assertEqual([c["what"] for c in vlanrules.limit_changes(changes, allowed)],
                         ["untagged VLAN: 1 → 20", "speed 1000 → 100"])
        panel = vlanrules.limit_summary({"panel": [[1, 0, 2, 3333, [1, 3333]]], "x": 1}, allowed)
        self.assertEqual(panel["panel"], [[1, 0, 2, None, [1]]])


class RulesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        htp = os.path.join(tmp.name, "htpasswd")
        for name in ("boss", "vera"):
            auth.set_htpasswd_user(htp, name, PW, rounds=4)
        self.cfg = config.parse({
            "demo": True, "database": os.path.join(tmp.name, "t.db"), "admins": ["boss"],
            "web": {"secure_cookies": False, "allowed_clients": ["192.0.2.0/24"]}, "auth": {"htpasswd": htp},
            "sites": [{"name": "Open", "switches": [{"name": "Front", "host": "192.0.2.1"}]}]})
        app = create_app(self.cfg, poll_fn=poll)
        self.boss = TestClient(app, base_url="http://testserver", client=("192.0.2.50", 1))
        self.boss.__enter__()
        self.addCleanup(self.boss.__exit__, None, None, None)
        self.vera = TestClient(app, base_url="http://testserver", client=("192.0.2.50", 1))
        for client, name in ((self.boss, "boss"), (self.vera, "vera")):
            self.assertEqual(client.post("/api/login", json={"username": name, "password": PW}).status_code, 200)
        self.boss.get("/api/switches/front")
        self.boss.post("/api/users/htpasswd/vera", json={"role": "viewer", "own_password": PW, "sites": ["open"]})
        self.boss.post("/api/vlan-colors", json={"site": "", "colors": {"3333": "#123456", "20": "#abcdef"}})
        self.boss.post("/api/vlan-notes", json={"vlan": 3333, "text": "secret-note"})
        self.boss.post("/api/vlan-notes", json={"vlan": 20, "text": "stage audio"})

    def limit(self, spec, password=PW, client=None):
        return (client or self.boss).post("/api/vlan-limits", json={
            "users": [{"source": "htpasswd", "username": "vera", "spec": spec}], "own_password": password})

    def everything(self, client):
        paths = ("/api/me", "/api/sites", "/api/switches/front", "/api/topology", "/api/vlans", "/api/vlans/20",
                 "/api/devices", "/api/switches/front/devices")
        return " ".join(json.dumps(client.get(p).json()) for p in paths).casefold()

    def test_without_a_list_everything_shows(self):
        text = self.everything(self.vera)
        for word in HIDDEN:
            self.assertIn(word, text)

    def test_a_list_removes_the_other_vlans_everywhere(self):
        self.assertEqual(self.limit("1, 20").status_code, 200)
        text = self.everything(self.vera)
        for word in HIDDEN:
            self.assertNotIn(word, text)
        self.assertIn("stage audio", text)
        for word in HIDDEN:                                  # the test would see a leak
            self.assertIn(word, self.everything(self.boss))
        port = self.vera.get("/api/switches/front").json()["data"]["ports"][0]
        self.assertEqual((port["untagged"], port["tagged"], port["vlans_hidden"]), ([20], [1], 1))
        self.assertIsNone(self.vera.get("/api/switches/front").json()["data"]["ports"][1]["pvid"])
        self.assertEqual(self.vera.get("/api/vlans/3333").status_code, 404)
        self.assertEqual(self.vera.get("/api/vlans/20").status_code, 200)
        self.assertEqual([v["id"] for v in self.vera.get("/api/vlans").json()["vlans"]], [1, 20])
        panel = self.vera.get("/api/sites").json()["sites"][0]["switches"][0]["summary"]["panel"]
        self.assertNotIn(3333, [p[3] for p in panel] + [v for p in panel for v in p[4]])
        self.assertEqual(sorted(self.vera.get("/api/sites").json()["vlan_colors"]), ["20"])
        nodes = self.vera.get("/api/topology").json()["nodes"]
        self.assertNotIn(3333, [v for n in nodes for v in n["vlans"]])

    def test_only_administrators_set_lists_and_notes(self):
        self.assertEqual(self.limit("1", client=self.vera).status_code, 403)
        self.assertEqual(self.vera.get("/api/vlan-limits").status_code, 403)
        self.assertEqual(self.vera.post("/api/vlan-notes", json={"vlan": 20, "text": "x"}).status_code, 403)
        self.assertEqual(self.limit("1", password="wrong").status_code, 403)
        self.assertEqual(self.limit("1, abc").status_code, 422)
        self.assertEqual(self.boss.post("/api/vlan-notes", json={"vlan": 5000, "text": "x"}).status_code, 422)
        self.assertEqual(self.boss.post("/api/vlan-notes", json={"vlan": 5, "text": "x" * 201}).status_code, 422)

    def test_a_list_never_limits_administrators_and_can_be_removed(self):
        self.boss.post("/api/vlan-limits", json={"users": [{"source": "htpasswd", "username": "boss", "spec": "1"}], "own_password": PW})
        self.assertIn("3333", json.dumps(self.boss.get("/api/switches/front").json()))
        self.limit("20")
        self.assertEqual(self.limit("").json()["users"], [])
        self.assertIn("3333", json.dumps(self.vera.get("/api/switches/front").json()))

    def test_notes_are_text_and_can_be_removed(self):
        notes = self.boss.get("/api/vlans").json()["notes"]
        self.assertEqual(notes["20"], "stage audio")
        self.boss.post("/api/vlan-notes", json={"vlan": 20, "text": "  "})
        self.assertNotIn("20", self.boss.get("/api/vlans").json()["notes"])
        r = self.boss.post("/api/vlan-notes", json={"vlan": 20, "text": "<b>x</b>\n  y"})
        self.assertEqual(r.json()["text"], "<b>x</b> y")          # stored as text; the page shows text nodes
