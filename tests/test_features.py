"""VLAN colour import and neighbour discovery (no network)."""
import asyncio
import importlib.util
import tempfile
import threading
import unittest
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from switch_overview import config, demo, inventory, neighbors, snmp
from switch_overview.poller import Poller
from switch_overview.store import Store
from switch_overview.web import create_app
from switch_overview.worker import Worker

from .test_web import PW, grant, make_cfg

BASE = {"sites": [{"name": "A", "switches": [{"name": "one", "host": "192.0.2.1"},
                                             {"name": "two", "host": "192.0.2.2"}]}]}


class ParseTest(unittest.TestCase):
    def test_port_id(self):
        mac = b"@????@"                       # made up; reads like text, but is a MAC
        self.assertEqual(snmp.port_id(mac, 3), "40:3f:3f:3f:3f:40")
        self.assertEqual(snmp.port_id(mac, None), "@????@")                  # without a subtype: text
        self.assertEqual(snmp.port_id(bytes([1, 192, 0, 2, 7]), 4), "192.0.2.7")
        for raw, subtype in ((b"0/12", 5), (b"eth0\x00", 7), (b"00:11:22:33:44:55", 3), (b"Gi1/0/1", None)):
            self.assertEqual(snmp.port_id(raw, subtype), raw.rstrip(b"\x00").decode())
        self.assertEqual((snmp.port_id(b"", 5), snmp.port_id(b"\x1b[31m", 7)), ("", "1b:5b:33:31:6d"))

    def test_man_addresses(self):
        table = {"0.5.1.1.4.192.0.2.7": 2, "0.6.1.2.16.1.2.3.4": 2, "0.7.1.1.4.999.0.0.1": 2, "x": 1}
        self.assertEqual(snmp.man_addresses(table), {("0", "5", "1"): ["192.0.2.7"]})

    def test_config_defaults_and_limits(self):
        cfg = config.parse(BASE)
        self.assertEqual((cfg.color_editors, cfg.discovery_users, cfg.discovery_networks), ((), (), ()))
        for bad in ({"color_editors": "alice"}, {"discovery": {"networks": ["0.0.0.0/0"]}},
                    {"discovery": {"networks": ["nonsense"]}}, {"discovery": {"foo": 1}}):
            with self.subTest(bad=bad), self.assertRaises(config.ConfigError):
                config.parse({**BASE, **bad})

    def test_probe_address_and_matching(self):
        cfg = config.parse({**BASE, "discovery": {"networks": ["192.0.2.0/24"]}})
        self.assertEqual(neighbors.probe_address(cfg, {"address": "192.0.2.50"}), "192.0.2.50")
        for lldp in (None, {}, {"address": "198.51.100.1"}, {"address": "127.0.0.1"}):
            with self.subTest(lldp=lldp), self.assertRaises(ValueError):
                neighbors.probe_address(cfg, lldp)
        self.assertEqual(neighbors.known_switch(cfg, "one", {"address": "192.0.2.2"}, {}), "two")
        self.assertEqual(neighbors.known_switch(cfg, "one", {"sys_name": "Core"}, {"two": "core"}), "two")
        self.assertIsNone(neighbors.known_switch(cfg, "one", {"sys_name": "x"}, {"one": "x"}))

    def test_inventory(self):
        cfg = config.parse({**BASE, "discovery": {"users": ["a"], "networks": ["192.0.2.0/24"]}})
        row = {"host": "192.0.2.9", "snmp_from": "one", "switch_id": "one", "switch_name": "New",
               "site_id": "b", "site_name": "B"}
        for _ in range(2):                       # applying again must not duplicate
            inventory.apply(cfg, [row])
        self.assertEqual([s.id for s in cfg.sites], ["a", "b"])
        added = cfg.switch("one-2")
        self.assertEqual((added.host, added.snmp, added.snmp_from), ("192.0.2.9", cfg.switch("one").snmp, "one"))
        for change in ({"host": "198.51.100.9"}, {"host": "192.0.2.2"}, {"snmp_from": "gone"}, {"site_id": None}):
            inventory.apply(cfg, [{**row, **change}])
            self.assertEqual(([s.id for s in cfg.sites], len(cfg.all_switches())), (["a"], 2), change)
        self.assertEqual(inventory.placement(cfg, "One", "a"), ("one-2", "a", "A"))


class BracketTest(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "deploy" / "setup_helper.py"
        spec = importlib.util.spec_from_file_location("setup_helper", path)
        self.helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.helper)

    def test_repair(self):
        old = ('title: "x"  # keep me\n'
               "color_editors: alice\n"
               "discovery:\n"
               "  users: alice, bob   # two\n"
               "  networks: 192.0.2.0/24\n"
               "web:\n"
               '  trusted_proxies: "::1"\n'
               "  allowed_clients: [192.0.2.0/24]\n")
        new, lines = self.helper.add_brackets(old)
        self.assertEqual(lines, [1, 3, 4, 6])
        self.assertIn("# keep me", new)
        self.assertIn("# two", new)
        data = yaml.safe_load(new)
        self.assertEqual(data["color_editors"], ["alice"])
        self.assertEqual(data["discovery"], {"users": ["alice", "bob"], "networks": ["192.0.2.0/24"]})
        self.assertEqual(data["web"], {"trusted_proxies": ["::1"], "allowed_clients": ["192.0.2.0/24"]})
        self.assertEqual(self.helper.add_brackets(new), (new, []))

    def test_leaves_other_things_alone(self):
        for text in ("color_editors: [a]\n", "color_editors:\n", "a: [\n", "", "title: abc\n"):
            self.assertEqual(self.helper.add_brackets(text), (text, []), text)

    def test_hint(self):
        for raw in ({"color_editors": "a"}, {"discovery": {"users": "a"}}, {"discovery": {"networks": "x"}}):
            with self.assertRaisesRegex(config.ConfigError, "square brackets"):
                config.parse(raw)


class OfflineAckTest(unittest.TestCase):
    def test_ack_ends_with_the_next_answer(self):
        from switch_overview.store import OFFLINE_ACK
        store = Store(":memory:")
        store.save_error("one", 100.0, "timeout", 1.0)
        store.ack_set("one", OFFLINE_ACK, "ann", 101.0)
        self.assertEqual(store.acks_all()["one"][OFFLINE_ACK]["by"], "ann")
        store.save_error("one", 200.0, "timeout", 1.0)            # still down: stays acknowledged
        self.assertIn("one", store.acks_all())
        store.save_ok("one", 300.0, {"ports": []})                  # answers (no health table at all)
        self.assertNotIn("one", store.acks_all())


class SpeedTest(unittest.TestCase):
    def test_view_does_not_wait_for_the_poll(self):
        cfg = config.parse({**BASE, "refresh_on_view_seconds": 0, "database": ":memory:"})

        async def main():
            store = Store(":memory:")
            gate = asyncio.Event()

            async def slow(sw):
                await gate.wait()
                return {"model": "new", "sys": {}, "ports": []}

            poller = Poller(cfg, store, slow)
            store.save_ok("one", 1.0, {"model": "old", "sys": {}, "ports": []})
            for _ in range(3):            # answers at once; only one poll runs
                row, refreshing = await asyncio.wait_for(poller.view("one"), 1)
                self.assertEqual((row["snapshot"]["model"], refreshing), ("old", True))
                await asyncio.sleep(0.05)
            gate.set()
            await asyncio.gather(*poller._running)
            self.assertEqual(store.get("one")["snapshot"]["model"], "new")

        asyncio.run(main())

    def test_worker_runs_elsewhere_and_cancels(self):
        async def main():
            worker, cancelled = Worker(), threading.Event()

            async def where():
                return threading.current_thread().name

            async def hang():
                try:
                    await asyncio.sleep(30)
                except asyncio.CancelledError:
                    cancelled.set()
                    raise

            self.assertEqual(await worker.wrap(where)(), "snmp")
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(worker.wrap(hang)(), 0.1)
            self.assertTrue(cancelled.wait(2))
            worker.stop()
            self.assertFalse(worker.thread.is_alive())

        asyncio.run(main())


class ApiTest(unittest.TestCase):
    def start(self, editors=("alice",), users=("alice",), networks=("203.0.113.0/24",), admin=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg, _ = make_cfg(tmp.name)
        cfg.color_editors, cfg.discovery_users = editors, users
        cfg.admins = ("alice",) if admin else ()
        grant(cfg, "alice")                       # a viewer who may see the configured site
        cfg.discovery_networks = networks
        self.probes = []
        self.other = None             # set to a dict: every probe finds this device (not a switch)

        async def identify(sw):
            self.probes.append(sw.host)
            return self.other or await demo.identify(sw)

        self.cfg = cfg

        ptrs = self.ptrs = {"203.0.113.9": "new.example.net"}

        class Dns:      # no real lookups in tests
            names = {"new.example.net": ["203.0.113.9"], "far.example.net": ["198.51.100.9"]}

            async def resolve(self, name):
                return self.names.get(name, [])

            async def reverse(self, address):
                return ptrs.get(address, "")

        client = TestClient(create_app(cfg, poll_fn=demo.poll_switch, identify_fn=identify, dns=Dns()),
                            base_url="http://testserver", client=("192.0.2.50", 1))
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def login(self, client):
        self.assertEqual(client.post("/api/login", json={"username": "alice", "password": PW}).status_code, 200)

    def neighbor_port(self, client):
        data = client.get("/api/switches/sw-1").json()["data"]
        return next(p["port"] for p in data["ports"] if p["neighbors"])

    def test_color_import(self):
        client = self.start(admin=True)
        body = {"colors": {"10": "#AABBCC"}}
        self.assertEqual(client.post("/api/vlan-colors", json=body).status_code, 401)
        self.login(client)
        self.assertTrue(client.get("/api/me").json()["can_edit_colors"])
        self.assertEqual(client.post("/api/vlan-colors", json=body,
                                     headers={"Origin": "https://evil.example"}).status_code, 403)
        for bad in ({"colors": {"0": "#000000"}}, {"colors": {"10": "red"}}, {"colors": {}},
                    {"colors": {"10": "#000000"}, "x": 1}):
            self.assertEqual(client.post("/api/vlan-colors", json=bad).status_code, 422, bad)
        self.assertEqual(client.post("/api/vlan-colors", json=body).status_code, 200)
        self.assertEqual(client.get("/api/sites").json()["vlan_colors"]["10"], "#aabbcc")
        self.assertEqual(client.get("/api/switches/sw-1").json()["vlan_colors"]["10"], "#aabbcc")
        typed = {"colors": {"10": "#aabbcc"}, "types": {"10": "Audio Dante\u001b[31m" + "x" * 200}}
        self.assertEqual(client.post("/api/vlan-colors", json=typed).status_code, 200)
        shown = client.get("/api/switches/sw-1").json()["vlan_types"]["10"]
        self.assertEqual((shown[:11], len(shown), "\u001b" in shown), ("Audio Dante", 64, False))
        client.delete("/api/vlan-colors")
        self.assertNotIn("10", client.get("/api/sites").json()["vlan_colors"])
        self.assertEqual(client.get("/api/sites").json()["vlan_types"], {})

    def test_color_import_needs_permission(self):
        client = self.start(editors=())
        self.login(client)
        self.assertFalse(client.get("/api/me").json()["can_edit_colors"])
        self.assertEqual(client.post("/api/vlan-colors", json={"colors": {"10": "#000000"}}).status_code, 403)
        self.assertEqual(client.delete("/api/vlan-colors").status_code, 403)

    def test_colors_per_site(self):
        client = self.start()                      # alice: colour editor, sees site-a, no admin
        self.login(client)
        everywhere = {"colors": {"10": "#000000"}}
        self.assertEqual(client.post("/api/vlan-colors", json=everywhere).status_code, 403)
        self.assertEqual(client.delete("/api/vlan-colors").status_code, 403)
        self.assertEqual(client.post("/api/vlan-colors", json={**everywhere, "site": "nope"}).status_code, 404)
        own = {"colors": {"10": "#111111"}, "types": {"10": "Video"}, "site": "site-a"}
        self.assertEqual(client.post("/api/vlan-colors", json=own).status_code, 200)
        site = client.get("/api/sites").json()["sites"][0]
        self.assertEqual((site["vlan_colors"], site["vlan_types"], site["own_colors"]),
                         ({"10": "#111111"}, {"10": "Video"}, True))
        self.assertEqual(client.get("/api/switches/sw-1").json()["vlan_colors"]["10"], "#111111")
        self.assertNotIn("10", client.get("/api/sites").json()["vlan_colors"])      # not for all sites
        self.assertNotIn("10", client.get("/api/vlans").json()["vlan_colors"])
        self.assertEqual(client.delete("/api/vlan-colors?site=site-a").status_code, 200)
        self.assertNotIn("vlan_colors", client.get("/api/sites").json()["sites"][0])

    def test_where_a_color_comes_from(self):
        client = self.start(admin=True)
        self.login(client)
        self.assertEqual(client.get("/api/vlan-colors/123").json(), {"vlan": 123, "scopes": [], "all_sites": None})
        client.post("/api/vlan-colors", json={"colors": {"123": "#112233"}})
        client.post("/api/vlan-colors", json={"colors": {"123": "#00aa00"}, "site": "site-a"})
        found = client.get("/api/vlan-colors/123").json()
        self.assertEqual(found["all_sites"], "#112233")
        self.assertEqual([(s["scope"].split(" ")[0], s["color"]) for s in found["scopes"]], [("imported", "#112233"), ("imported", "#00aa00")])
        self.assertIn("for all sites", found["scopes"][0]["scope"])
        self.assertEqual(client.get("/api/vlan-colors/0").status_code, 422)

    def test_color_origin_is_for_administrators(self):
        client = self.start()
        self.login(client)
        self.assertEqual(client.get("/api/vlan-colors/123").status_code, 403)

    def test_site_colors_win(self):
        client = self.start(admin=True)
        self.login(client)
        client.post("/api/vlan-colors", json={"colors": {"10": "#000000", "20": "#222222"}})
        client.post("/api/vlan-colors", json={"colors": {"10": "#111111"}, "site": "site-a"})
        shown = client.get("/api/switches/sw-1").json()["vlan_colors"]
        self.assertEqual((shown["10"], shown["20"]), ("#111111", "#222222"))
        self.assertEqual(client.get("/api/topology").json()["vlan_colors"]["10"], "#000000")
        self.assertEqual(client.get("/api/topology?site=site-a").json()["vlan_colors"]["10"], "#111111")

    def test_login_page_text(self):
        client = self.start(admin=True)
        default = client.get("/api/login-page").json()                  # before logging in
        self.assertEqual(default["heading"], "AV Switch Management System")
        body = {"heading": "Town Hall\u001b[31m", "subtitle": "AV network"}
        self.assertEqual(client.post("/api/login-page", json=body).status_code, 401)
        self.login(client)
        self.assertEqual(client.post("/api/login-page", json=body,
                                     headers={"Origin": "https://evil.example"}).status_code, 403)
        for bad in ({"heading": "x" * 65}, {"subtitle": "x" * 161}, {"other": "x"}):
            self.assertEqual(client.post("/api/login-page", json=bad).status_code, 422, bad)
        self.assertEqual(client.post("/api/login-page", json=body).json(),
                         {"heading": "Town Hall[31m", "subtitle": "AV network", "sso": "", "reset": False})
        self.assertEqual(client.post("/api/login-page", json={"heading": "", "subtitle": ""}).json(), default)

    def test_login_heading_replaces_the_title_in_the_top_bar(self):
        client = self.start(admin=True)
        self.login(client)
        configured = client.get("/api/me").json()["title"]                 # nothing set: the configured title
        self.assertEqual(client.get("/api/sites").json()["title"], configured)
        client.post("/api/login-page", json={"heading": "Town Hall", "subtitle": ""})
        self.assertEqual(client.get("/api/me").json()["title"], "Town Hall")
        self.assertEqual(client.get("/api/sites").json()["title"], "Town Hall")
        client.post("/api/login-page", json={"heading": "", "subtitle": ""})
        self.assertEqual(client.get("/api/me").json()["title"], configured)

    def test_general_options(self):
        client = self.start(admin=True)
        self.assertEqual(client.get("/api/options").status_code, 401)
        self.login(client)
        self.assertEqual(client.get("/api/options").json(), {"handout_format": "pdf", "handout_paper": "a4", "handout_colors": "colour", "client_dns": "on", "patch_console": "on"})
        self.assertEqual(client.post("/api/options", json={"handout_format": "png", "handout_paper": "letter"},
                                     headers={"Origin": "https://evil.example"}).status_code, 403)
        for bad in ({"handout_format": "doc"}, {"handout_paper": "a0"}, {"other": "x"}):
            self.assertEqual(client.post("/api/options", json=bad).status_code, 422, bad)
        self.assertEqual(client.post("/api/options", json={"handout_format": "png", "handout_paper": "letter",
                                                                  "handout_colors": "mono", "client_dns": "off"}).json(),
                         {"handout_format": "png", "handout_paper": "letter", "handout_colors": "mono", "client_dns": "off", "patch_console": "on"})
        self.assertEqual(client.get("/api/options").json()["handout_paper"], "letter")

    def test_general_options_admins_only(self):
        client = self.start()
        self.login(client)
        self.assertEqual(client.post("/api/options", json={"handout_format": "png"}).status_code, 403)
        self.assertEqual(client.get("/api/options").json()["handout_format"], "pdf")

    def test_whats_new_for_everybody_logged_in(self):
        client = self.start()
        self.assertEqual(client.get("/api/whats-new").status_code, 401)
        self.login(client)
        found = client.get("/api/whats-new").json()
        self.assertEqual(found["running"]["version"], found["version"])
        self.assertTrue(found["running"]["topics"])
        self.assertNotIn(found["version"], [r["version"] for r in found["older"]])

    def test_login_page_text_admins_only(self):
        client = self.start()
        self.login(client)
        self.assertEqual(client.post("/api/login-page", json={"heading": "x"}).status_code, 403)

    def test_seen_on_lists_the_ports(self):
        client = self.start()
        self.login(client)
        port = self.neighbor_port(client)
        client.post(f"/api/switches/sw-1/ports/{port}/discover")
        seen = client.get("/api/discovered").json()["entries"][0]["seen_on"]
        self.assertEqual((seen["port"], seen["ports"]), (port, [{"port": port, "blocked": False}]))

    def test_discover_chosen_neighbor(self):
        client = self.start()
        self.login(client)
        url = f"/api/switches/sw-1/ports/{self.neighbor_port(client)}/discover"
        # only addresses stored for this port can be chosen
        self.assertEqual(client.post(url + "?address=203.0.113.250").status_code, 404)
        self.assertEqual(self.probes, [])

    def test_discover(self):
        client = self.start()
        self.login(client)
        url = f"/api/switches/sw-1/ports/{self.neighbor_port(client)}/discover"
        found = client.post(url).json()
        self.assertTrue(found["ok"])
        self.assertEqual(self.probes, [found["address"]])
        self.assertEqual([e["host"] for e in client.get("/api/discovered").json()["entries"]],
                         [found["address"]])
        self.assertNotIn("community", str(found))
        self.assertEqual(client.post(url).status_code, 429)
        self.assertEqual(client.post("/api/switches/sw-1/ports/999/discover").status_code, 404)

    def test_other_devices_only_for_admins(self):
        for admin in (False, True):
            client = self.start(admin=admin)
            self.other = {"name": "edge", "model": "RT-1", "descr": "Edge router"}
            self.login(client)
            found = client.post(f"/api/switches/sw-1/ports/{self.neighbor_port(client)}/discover").json()
            entries = client.get("/api/discovered").json()["entries"]
            self.assertEqual((found["ok"], len(entries)), (admin, int(admin)), admin)
            if admin:
                self.assertFalse(entries[0]["switch"])
            else:
                self.assertNotIn("edge", str(found))

    def discover(self, client):
        url = f"/api/switches/sw-1/ports/{self.neighbor_port(client)}/discover"
        return client.post(url).json()["address"]

    def test_add_and_remove(self):
        client = self.start(admin=True)
        self.login(client)
        host = self.discover(client)
        url = f"/api/discovered/{host}/add"
        self.assertEqual(client.post(url, json={"name": "N", "site": "this"},
                                     headers={"Origin": "https://evil.example"}).status_code, 403)
        for bad in ({"name": "", "site": "this"}, {"name": "N", "site": "new"},
                    {"name": "N", "site": "other"}, {"name": "N", "site": "this", "host": "192.0.2.1"}):
            self.assertEqual(client.post(url, json=bad).status_code, 422, bad)
        r = client.post(url, json={"name": "Added One", "site": "this"}).json()
        self.assertEqual(r, {"switch_id": "added-one", "site_id": "site-a"})
        self.assertEqual(client.post(url, json={"name": "Again", "site": "this"}).status_code, 409)
        sw = client.get("/api/switches/added-one").json()
        self.assertEqual((sw["host"], sw["site"]["id"]), (host, "site-a"))
        self.assertTrue(sw["data"]["ports"])
        self.assertEqual(client.get("/api/discovered").json()["entries"][0]["switch_id"], "added-one")
        self.assertEqual(client.delete(f"/api/discovered/{host}").status_code, 200)
        self.assertEqual(client.get("/api/switches/added-one").status_code, 404)
        self.assertEqual(client.get("/api/discovered").json()["entries"], [])

    def test_added_to_new_site_survives_restart(self):
        client = self.start(admin=True)
        self.login(client)
        host = self.discover(client)
        client.post(f"/api/discovered/{host}/add", json={"name": "N", "site": "new", "site_name": "Roof"})
        self.assertEqual([s["name"] for s in client.get("/api/sites").json()["sites"]], ["Site A", "Roof"])
        client.__exit__(None, None, None)
        inventory.apply(self.cfg, [])                    # as freshly loaded from config.yaml
        client.__enter__()
        self.assertEqual(client.get("/api/switches/n").json()["site"]["name"], "Roof")

    def test_move_added_switch(self):
        client = self.start(admin=True)
        self.login(client)
        host = self.discover(client)
        url = f"/api/discovered/{host}/move"
        new = {"site": "new", "site_name": "Roof"}
        self.assertEqual(client.post(url, json=new).status_code, 422)        # not added yet
        client.post(f"/api/discovered/{host}/add", json={"name": "N", "site": "this"})
        self.assertEqual(client.post(url, json=new, headers={"Origin": "https://evil.example"}).status_code, 403)
        for bad in ({"site": "new"}, {"site": "existing", "site_id": "nope"}, {"site": "this"}):
            self.assertEqual(client.post(url, json=bad).status_code, 422, bad)
        self.assertEqual(client.post(url, json=new).json(), {"switch_id": "n", "site_id": "roof"})
        self.assertEqual(client.get("/api/switches/n").json()["site"]["name"], "Roof")
        entry = client.get("/api/discovered").json()["entries"][0]
        self.assertEqual(entry["site"], {"id": "roof", "name": "Roof"})
        client.post(url, json={"site": "existing", "site_id": "site-a"})
        self.assertEqual([s["id"] for s in client.get("/api/sites").json()["sites"]], ["site-a"])  # Roof is empty

    def test_dns_looked_up_again(self):
        client = self.start()
        self.login(client)
        host = self.discover(client)
        store = Store(self.cfg.database)
        store.discovered_dns(host, "", False)            # as saved before names were looked up
        store.close()
        listed = lambda c: c.get("/api/discovered").json()["entries"][0]["ptr"]
        self.assertEqual(listed(client), "")
        url = f"/api/discovered/{host}/dns"
        self.assertEqual(client.post(url, headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(client.post("/api/discovered/192.0.2.200/dns").status_code, 404)
        self.assertEqual(client.post(url).json()["entry"]["ptr"], "")      # still none
        self.ptrs[host] = "found.example.net"
        entry = client.post(url).json()["entry"]
        self.assertEqual((entry["ptr"], entry["ptr_ok"]), ("found.example.net", False))
        self.assertEqual(listed(client), "found.example.net")

    def test_move_config_switch(self):
        client = self.start(admin=True)
        self.login(client)
        switch = self.cfg.all_switches()[0]
        home = self.cfg.site(switch.site_id)
        sites = lambda: {s["id"]: [w["id"] for w in s["switches"]] for s in client.get("/api/sites").json()["sites"]}
        before = sites()
        client.get(f"/api/switches/{switch.id}")                                  # poll once
        move = lambda **body: client.post(f"/api/switches/{switch.id}/move", json=body)
        self.assertEqual(move(site="new", site_name="Annex").json()["site_id"], "annex")
        after = sites()
        self.assertEqual(after["annex"], [switch.id])
        self.assertNotIn(switch.id, after[home.id])
        data = client.get(f"/api/switches/{switch.id}").json()
        self.assertEqual((data["site"]["id"], data["added"], data["home"]["id"]), ("annex", False, home.id))
        self.assertIsNotNone(data["data"])                                       # port data stays
        self.assertEqual(client.post("/api/sites/annex", json={"name": "Annex 2"}).status_code, 200)
        self.assertEqual(client.get(f"/api/switches/{switch.id}").json()["site"]["name"], "Annex 2")
        # deleting the new site sends it home and keeps its data
        self.assertEqual(client.delete("/api/sites/annex").status_code, 200)
        self.assertEqual(sites(), before)
        self.assertIsNotNone(client.get(f"/api/switches/{switch.id}").json()["data"])
        # and moving back forgets the move
        move(site="new", site_name="Annex")
        self.assertEqual(move(site="existing", site_id=home.id).status_code, 200)
        self.assertEqual({k: sorted(v) for k, v in sites().items()}, {k: sorted(v) for k, v in before.items()})
        self.assertIsNone(client.get(f"/api/switches/{switch.id}").json()["home"])
        self.assertEqual(move(site="existing", site_id="nowhere").status_code, 422)
        self.assertEqual(client.post("/api/switches/nope/move", json={"site": "new", "site_name": "X"}).status_code, 404)

    def test_remove_from_site_again(self):
        client = self.start()
        self.login(client)
        port = self.neighbor_port(client)
        host = self.discover(client)
        url = f"/api/discovered/{host}/unadd"
        self.assertEqual(client.post(url).status_code, 422)                  # not added yet
        client.post(f"/api/discovered/{host}/add", json={"name": "N", "site": "this"})
        shown = lambda: next(p["neighbors"][0] for p in client.get("/api/switches/sw-1").json()["data"]["ports"] if p["port"] == port)
        self.assertEqual((shown()["switch_id"], shown()["added"]), ("n", {"host": host, "site": "Site A"}))
        self.assertEqual(client.post(url, headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(client.post(url).status_code, 200)
        self.assertEqual((shown()["switch_id"], "added" in shown()), (None, False))
        entry = client.get("/api/discovered").json()["entries"][0]
        self.assertEqual((entry["host"], entry["added"]), (host, False))
        self.assertEqual(client.get("/api/switches/n").status_code, 404)

    def test_rename_and_delete_site(self):
        client = self.start(admin=True)
        self.login(client)
        host = self.discover(client)
        client.post(f"/api/discovered/{host}/add", json={"name": "N", "site": "new", "site_name": "Roof"})
        names = lambda: [(s["id"], s["name"], s["added"]) for s in client.get("/api/sites").json()["sites"]]
        evil = {"Origin": "https://evil.example"}
        self.assertEqual(client.post("/api/sites/roof", json={"name": "x"}, headers=evil).status_code, 403)
        self.assertEqual(client.delete("/api/sites/roof", headers=evil).status_code, 403)
        for url, name, status in (("/api/sites/nope", "x", 404), ("/api/sites/roof", "site a", 409),
                                  ("/api/sites/roof", "\u0001", 422), ("/api/sites/roof", "", 422)):
            self.assertEqual(client.post(url, json={"name": name}).status_code, status, name)
        for site in ("roof", "site-a"):
            self.assertEqual(client.post(f"/api/sites/{site}", json={"name": f"New {site}"}).status_code, 200)
        self.assertEqual(names(), [("site-a", "New site-a", False), ("roof", "New roof", True)])
        client.get("/api/switches/n")
        self.assertEqual(client.delete("/api/sites/roof").status_code, 200)
        self.assertEqual(names(), [("site-a", "New site-a", False)])
        self.assertEqual(client.get("/api/switches/n").status_code, 404)
        entry = client.get("/api/discovered").json()["entries"][0]
        self.assertEqual((entry["host"], entry["added"], entry["switch_id"]), (host, False, None))

    def test_add_to_chosen_site(self):
        client = self.start()
        self.login(client)
        host = self.discover(client)
        client.post(f"/api/discovered/{host}/add", json={"name": "N", "site": "new", "site_name": "Roof"})
        client.delete(f"/api/discovered/{host}")
        host = self.discover_again(client)
        url = f"/api/discovered/{host}/add"
        self.assertEqual(client.post(url, json={"name": "N", "site": "existing", "site_id": "roof"}).status_code, 422)
        r = client.post(url, json={"name": "N", "site": "existing", "site_id": "site-a"})
        self.assertEqual(r.json(), {"switch_id": "n", "site_id": "site-a"})

    def discover_again(self, client):
        """Another neighbour port: the same address may not be probed twice in a row."""
        data = client.get("/api/switches/sw-1").json()["data"]
        port = [p["port"] for p in data["ports"] if p["neighbors"] and not p["neighbors"][0]["switch_id"]][1]
        return client.post(f"/api/switches/sw-1/ports/{port}/discover").json()["address"]

    def test_add_by_hand(self):
        client = self.start()
        self.login(client)
        url = "/api/discovered/check"
        for bad, status in (({"address": "bad host;x"}, 422), ({"address": "nowhere.example.net"}, 422),
                            ({"address": "far.example.net"}, 422), ({"address": "198.51.100.9"}, 422),
                            ({"address": "203.0.113.9", "snmp_from": "nope"}, 422),
                            ({"address": "203.0.113.9", "community": "x"}, 422)):
            self.assertEqual(client.post(url, json=bad).status_code, status, bad)
        self.assertEqual(self.probes, [])          # nothing was sent anywhere
        r = client.post(url, json={"address": "new.example.net"}).json()
        self.assertEqual(self.probes, ["203.0.113.9"])
        self.assertEqual((r["entry"]["host"], r["entry"]["ptr"], r["entry"]["ptr_ok"], r["entry"]["seen_on"]),
                         ("203.0.113.9", "new.example.net", True, None))
        r = client.post("/api/discovered/203.0.113.9/add",
                        json={"name": "Hand", "site": "existing", "site_id": "site-a"})
        self.assertEqual(r.status_code, 200)
        added = self.cfg.switch("hand")
        self.assertEqual((added.snmp, added.snmp_from), (self.cfg.snmp_defaults, inventory.DEFAULTS))
        self.assertEqual(client.post(url, json={"address": "203.0.113.9"}).status_code, 409)

    def test_add_by_hand_needs_permission(self):
        client = self.start(users=())
        self.login(client)
        self.assertEqual(client.post("/api/discovered/check", json={"address": "203.0.113.9"}).status_code, 403)

    def test_adding_needs_permission(self):
        client = self.start(users=())
        self.login(client)
        self.assertEqual(client.get("/api/discovered").status_code, 403)
        self.assertEqual(client.post("/api/discovered/203.0.113.1/add",
                                     json={"name": "N", "site": "this"}).status_code, 403)
        self.assertEqual(client.delete("/api/discovered/203.0.113.1").status_code, 403)

    def test_discover_refused(self):
        for kwargs, status in (({"users": ()}, 403), ({"networks": ("192.0.2.0/24",)}, 422),
                               ({"networks": ()}, 422)):
            with self.subTest(kwargs=kwargs):
                client = self.start(**kwargs)
                self.login(client)
                url = f"/api/switches/sw-1/ports/{self.neighbor_port(client)}/discover"
                self.assertEqual(client.post(url).status_code, status)
                self.assertEqual(self.probes, [])


if __name__ == "__main__":
    unittest.main()
