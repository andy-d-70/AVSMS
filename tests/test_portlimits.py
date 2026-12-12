"""Port restrictions per switch (python -m unittest -v)."""
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from switch_overview import access, auth, config, portlimits, web

PASSWORD = "p" * 20


def port(number, vlan, tagged=(), oper="up", neighbour=None, alias=None):
    return {"port": number, "ifindex": number, "name": f"0/{number}", "media": "copper", "admin": "up", "oper": oper,
            "speed": 1000, "pvid": vlan, "untagged": [vlan], "tagged": list(tagged), "poe": None,
            "alias": f"alias-{number}" if alias is None else alias,
            "neighbors": [neighbour] if neighbour else []}


async def poll(sw):
    ports = [port(1, 15), port(2, 30), port(3, 1, oper="down"), port(4, 15), port(5, 16),
             port(6, 15, neighbour={"sys_name": "amp-secret", "port_id": "1"}),
             port(8, 15, tagged=[30], neighbour={"sys_name": "Two", "address": "192.0.2.12", "port_id": "8"})]
    if sw.id == "two":
        ports = [port(1, 30), port(8, 15, tagged=[30], neighbour={"sys_name": "One", "address": "192.0.2.11", "port_id": "8"})]
    return {"model": "M4250-10G2F-PoE+", "sys": {"name": sw.name}, "ports": ports,
            "vlans": {"1": "default", "15": "Dante", "16": "Dante 2", "30": "Light"}}


class RulesTest(unittest.TestCase):
    def test_own_and_group_entries_add_up_and_the_vlan_list_narrows(self):
        rows = [{"switch_id": "one", "source": "ldap", "subject": "audio", "grp": 0, "ports": "1-2", "vlans": "15"},
                {"switch_id": "one", "source": "ldap", "subject": "CN=Crew", "grp": 1, "ports": "2-3", "vlans": "16"},
                {"switch_id": "one", "source": "htpasswd", "subject": "audio", "grp": 0, "ports": "9", "vlans": ""}]
        user = {"source": "ldap", "username": "Audio", "groups": ["cn=crew"]}
        found = portlimits.compile_for(rows, user, None, {})
        self.assertEqual(found, {"one": {1: frozenset({15}), 2: frozenset({15, 16}), 3: frozenset({16})}})
        narrowed = portlimits.compile_for(rows, user, frozenset({16, 99}), {})
        self.assertEqual(narrowed["one"], {1: frozenset(), 2: frozenset({16}), 3: frozenset({16})})

    def test_a_damaged_entry_restricts_to_nothing(self):
        rows = [{"switch_id": "one", "source": "local", "subject": "a", "grp": 0, "ports": "x", "vlans": ""}]
        self.assertEqual(portlimits.compile_for(rows, {"source": "local", "username": "a"}, None, {}), {"one": {}})


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        htpasswd = os.path.join(self.tmp.name, "htpasswd")
        for name in ("admin", "audio"):
            auth.set_htpasswd_user(htpasswd, name, PASSWORD, rounds=10)
        cfg = config.parse({"database": os.path.join(self.tmp.name, "data.db"), "admins": ["admin"],
                            "web": {"allowed_clients": ["192.0.2.0/24"], "secure_cookies": False},
                            "auth": {"htpasswd": htpasswd, "otp": "off"},
                            "sites": [{"name": "Hall", "switches": [{"name": "One", "host": "192.0.2.11"},
                                                                    {"name": "Two", "host": "192.0.2.12"}]}]})
        self.app = web.create_app(cfg, poll_fn=poll)
        self.admin = TestClient(self.app, client=("192.0.2.50", 1))
        self.admin.__enter__()
        self.addCleanup(self.admin.__exit__, None, None, None)
        self.login(self.admin, "admin")
        self.audio = TestClient(self.app, client=("192.0.2.51", 1))
        self.login(self.audio, "audio")
        for sid in ("one", "two"):
            self.admin.get(f"/api/switches/{sid}")
        self.assertEqual(self.admin.post("/api/users/htpasswd/audio", json={"role": "viewer", "sites": ["hall"],
                                                                           "own_password": PASSWORD}).status_code, 200)
        self.assertEqual(self.limit(ports="1-4", vlans="15-18").status_code, 200)

    def login(self, client, name):
        self.assertEqual(client.post("/api/login", json={"username": name, "password": PASSWORD}).status_code, 200)

    def limit(self, client=None, **values):
        return (client or self.admin).post("/api/port-limits", json={"switch_id": "one", "source": "htpasswd",
                                                                     "subject": "audio", **values})

    def ports(self, client, sid="one"):
        data = client.get(f"/api/switches/{sid}").json()["data"]
        return {p["port"]: p for p in data["ports"]}, data["vlans"]

    def test_the_switch_page(self):
        ports, vlans = self.ports(self.audio)
        self.assertEqual({n: p["access"] for n, p in ports.items()},
                         {1: "own", 2: "others", 3: "own", 4: "own", 5: "outside", 6: "outside", 8: "uplink"})
        self.assertEqual((ports[2]["alias"], ports[2]["untagged"], ports[2]["oper"]), ("", [], "up"))
        self.assertEqual((ports[5]["alias"], ports[5]["neighbors"], ports[5]["oper"]), ("", [], "unknown"))
        self.assertEqual((ports[8]["untagged"], ports[8]["tagged"]), ([15], []))      # readable, their VLANs only
        self.assertEqual(sorted(vlans), ["15", "16"])
        self.assertNotIn("amp-secret", self.audio.get("/api/switches/one").text)

    def test_other_switches_and_administrators_are_not_touched(self):
        ports, _ = self.ports(self.audio, "two")
        self.assertEqual(ports[1]["untagged"], [30])
        self.assertNotIn("access", ports[1])
        ports, vlans = self.ports(self.admin)
        self.assertEqual(ports[5]["alias"], "alias-5")
        self.assertIn("30", vlans)

    def test_lists_search_panel_and_map_show_no_more(self):
        for path in ("/api/devices", "/api/vlans", "/api/vlans/15", "/api/sites", "/api/topology"):
            self.assertNotIn("amp-secret", self.audio.get(path).text, path)
            self.assertNotIn("alias-5", self.audio.get(path).text, path)
        panel = self.audio.get("/api/sites").json()["sites"][0]["switches"][0]["summary"]["panel"]
        self.assertEqual([p[3] for p in panel], [15, None, None, 15, None, None, 15])      # port 3: default VLAN, not named
        link = self.audio.get("/api/topology").json()["links"][0]
        self.assertEqual((link["vlans"], link["diff"], link["mismatch"]), ([15], [], False))

    def test_changing_and_removing(self):
        entries = self.admin.get("/api/port-limits/one").json()["limits"]
        self.assertEqual(entries, [{"source": "htpasswd", "subject": "audio", "group": False,
                                    "ports": "1-4", "vlans": "15-18"}])
        self.assertEqual(self.limit(ports="").json()["limits"], [])
        ports, _ = self.ports(self.audio)
        self.assertEqual(ports[5]["alias"], "alias-5")

    def test_who_may_and_what_is_refused(self):
        self.assertEqual(self.limit(self.audio, ports="1-48").status_code, 403)
        self.assertEqual(self.audio.get("/api/port-limits/one").status_code, 403)
        for bad in ({"ports": "a"}, {"ports": "1-2", "vlans": "nothing"}, {"ports": "0"}, {"ports": "1", "group": True}):
            self.assertEqual(self.limit(**bad).status_code, 422, bad)
        self.assertEqual(self.limit(switch_id="nope", ports="1").status_code, 404)


if __name__ == "__main__":
    unittest.main()
