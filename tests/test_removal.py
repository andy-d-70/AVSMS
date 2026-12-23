"""Removing config.yaml sites and switches, and looking at a switch without adding it."""
import importlib.util
import logging
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import yaml

from switch_overview import demo, inventory, status
from switch_overview.store import Store

from . import test_features


class Base(unittest.TestCase):
    start = test_features.ApiTest.start
    login = test_features.ApiTest.login
    discover = test_features.ApiTest.discover
    neighbor_port = test_features.ApiTest.neighbor_port

    def begin(self, **how):
        client = self.start(**how)
        self.login(client)
        return client

    def shown(self, client):
        return {s["id"]: [sw["id"] for sw in s["switches"]] for s in client.get("/api/sites").json()["sites"]}

    def removed(self, client):
        return [(r["kind"], r["id"]) for r in client.get("/api/sites").json()["removed"]]

    def restore(self, client, kind, ident):
        return client.post("/api/removed/restore", json={"kind": kind, "id": ident}).status_code

    def restart(self, client):
        client.__exit__(None, None, None)
        inventory.apply(self.cfg, [])                    # as freshly loaded from config.yaml
        client.__enter__()


class RemovalTest(Base):
    def test_only_administrators(self):
        client = self.begin()
        self.assertEqual(client.post("/api/switches/sw-1/remove").status_code, 403)
        self.assertEqual(client.delete("/api/sites/site-a").status_code, 403)
        self.assertEqual(self.restore(client, "switch", "sw-1"), 403)
        self.assertNotIn("removed", client.get("/api/sites").json())

    def test_switch(self):
        client = self.begin(admin=True)
        evil = {"Origin": "https://evil.example"}
        self.assertEqual(client.post("/api/switches/sw-1/remove", headers=evil).status_code, 403)
        client.get("/api/switches/sw-1")
        self.assertEqual(client.post("/api/switches/sw-1/remove").status_code, 200)
        self.assertEqual(self.shown(client), {"site-a": ["sw-2"]})
        self.assertEqual(client.get("/api/switches/sw-1").status_code, 404)
        self.assertNotIn("sw-1", str(client.get("/api/topology").json()["nodes"]))
        self.assertEqual(client.post("/api/switches/sw-1/remove").status_code, 404)
        self.restart(client)
        self.assertEqual((self.shown(client), self.removed(client)), ({"site-a": ["sw-2"]}, [("switch", "sw-1")]))
        self.assertEqual(self.restore(client, "switch", "sw-1"), 200)
        self.assertEqual((self.shown(client), self.removed(client)), ({"site-a": ["sw-1", "sw-2"]}, []))
        self.assertTrue(client.get("/api/switches/sw-1").json()["data"])
        self.assertEqual(self.restore(client, "switch", "sw-1"), 404)

    def test_site_with_added_and_moved_switches(self):
        client = self.begin(admin=True)
        host = self.discover(client)
        client.post(f"/api/discovered/{host}/add", json={"name": "N", "site": "this"})
        client.post("/api/switches/sw-2/move", json={"site": "new", "site_name": "Roof"})
        self.assertEqual(client.delete("/api/sites/site-a").status_code, 200)
        self.assertEqual(self.shown(client), {"roof": ["sw-2"]})            # moved away earlier: stays
        entry = client.get("/api/discovered").json()["entries"][0]
        self.assertEqual((entry["added"], entry["switch_id"]), (False, None))
        # a new site with the same name gets another id, and so no old permissions
        r = client.post(f"/api/discovered/{host}/add", json={"name": "SW 1", "site": "new", "site_name": "Site A"})
        self.assertEqual(r.json(), {"switch_id": "sw-1-2", "site_id": "site-a-2"})
        self.restart(client)
        self.assertEqual(sorted(self.shown(client)), ["roof", "site-a-2"])
        self.assertEqual(self.restore(client, "site", "site-a"), 200)
        self.assertEqual(self.shown(client), {"site-a": ["sw-1"], "roof": ["sw-2"], "site-a-2": ["sw-1-2"]})

    def test_restore_needs_the_site_and_config_wins(self):
        client = self.begin(admin=True)
        client.post("/api/switches/sw-1/remove")
        client.delete("/api/sites/site-a")
        self.assertEqual(self.restore(client, "switch", "sw-1"), 409)
        self.assertEqual(self.restore(client, "site", "site-a"), 200)
        self.assertEqual(self.shown(client), {"site-a": ["sw-2"]})          # sw-1 was removed on its own
        self.assertEqual(self.restore(client, "switch", "sw-1"), 200)

    def test_settings_of_a_removed_switch_stay_usable(self):
        client = self.begin(admin=True)
        host = self.discover(client)                         # reached with the settings of sw-1
        client.post(f"/api/discovered/{host}/add", json={"name": "N", "site": "new", "site_name": "Roof"})
        client.post("/api/switches/sw-1/remove")
        self.assertEqual(self.shown(client)["roof"], ["n"])
        self.assertTrue(client.get("/api/switches/n").json()["data"])


class LookTest(Base):
    def test_look_without_adding(self):
        client = self.begin(admin=True)
        host = self.discover(client)
        polled = []

        async def poll(sw):
            polled.append(sw.host)
            return await demo.poll_switch(sw)

        self.poller(client).poll_fn = poll
        url = f"/api/discovered/{host}/look"
        self.assertEqual(client.post(url, headers={"Origin": "https://evil.example"}).status_code, 403)
        seen = client.post(url).json()
        self.assertEqual((seen["host"], seen["preview"], seen["error"]), (host, True, None))
        self.assertTrue(seen["data"]["ports"])
        self.assertNotIn("community", str(seen))
        client.post(url)
        client.post(url + "?again=true")                    # too soon: the same answer
        self.assertEqual(polled, [host])
        self.assertEqual(sum(self.shown(client).values(), []), ["sw-1", "sw-2"])
        self.assertIsNone(client.get("/api/discovered").json()["entries"][0]["switch_id"])

    def poller(self, client):
        """The running poller, found in the endpoint's closure."""
        route = next(r for r in client.app.routes if getattr(r, "path", "") == "/api/discovered/{host}/look")
        cells = dict(zip(route.endpoint.__code__.co_freevars, route.endpoint.__closure__))
        read = cells["read"].cell_contents
        cells = dict(zip(read.__code__.co_freevars, read.__closure__))
        return cells["state"].cell_contents["poller"]

    def test_only_listed_addresses_and_permitted_users(self):
        client = self.begin(users=())
        self.assertEqual(client.post("/api/discovered/203.0.113.9/look").status_code, 403)
        client = self.begin()
        self.assertEqual(client.post("/api/discovered/203.0.113.250/look").status_code, 404)
        host = self.discover(client)
        self.cfg.discovery_networks = ("198.51.100.0/24",)
        self.assertEqual(client.post(f"/api/discovered/{host}/look").status_code, 422)

    def test_a_switch_in_the_overview_is_opened_there(self):
        client = self.begin(admin=True)
        host = self.discover(client)
        client.post(f"/api/discovered/{host}/add", json={"name": "N", "site": "this"})
        self.assertEqual(client.post(f"/api/discovered/{host}/look").status_code, 409)


class ExploreTest(Base):
    def targets(self, client, **body):
        r = client.post("/api/explore/targets", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_neighbours_of_a_site_each_once(self):
        client = self.begin(admin=True)
        client.get("/api/switches/sw-1")
        found = self.targets(client, site="site-a")["targets"]
        addresses = [t["address"] for t in found]
        self.assertTrue(addresses)
        self.assertEqual(len(addresses), len(set(addresses)))
        self.assertEqual({t["from"] for t in found} - {"sw-1", "sw-2"}, set())
        self.assertEqual(self.probes, [])                       # only a list, nothing is asked
        self.assertEqual(client.post("/api/explore/targets", json={"site": "nope"}).status_code, 404)
        self.assertEqual(client.post("/api/explore/targets", json={},
                                     headers={"Origin": "https://evil.example"}).status_code, 403)

    def test_says_why_neighbours_are_not_asked(self):
        client = self.begin(admin=True)
        client.get("/api/switches/sw-1")
        store = Store(self.cfg.database)
        snapshot = store.get("sw-1")["snapshot"]
        quiet, far = {"sys_name": "quiet"}, {"sys_name": "far", "address": "198.51.100.9"}
        for port in snapshot["ports"]:
            port.pop("lldp", None)
            port["neighbors"] = []
        snapshot["ports"][0]["neighbors"] = [quiet, far]
        snapshot["ports"][1]["neighbors"] = [quiet, {"address": self.cfg.switch("sw-2").host}]
        store.save_ok("sw-1", time.time(), snapshot)
        store.close()
        plan = self.targets(client, nodes=["sw-1"])
        self.assertEqual((plan["targets"], plan["no_address"], plan["outside"], plan["in_overview"]), ([], 1, 1, 1))
        self.assertEqual(plan["outside_addresses"], ["198.51.100.9"])

    def test_needs_the_right_to_discover(self):
        client = self.begin(users=())
        self.assertEqual(client.post("/api/explore/targets", json={}).status_code, 403)

    def test_walk_on_from_a_device_that_is_not_added(self):
        client = self.begin(admin=True)
        host = self.discover(client)
        self.assertNotIn(host, [t["address"] for t in self.targets(client)["targets"]])   # listed already
        nodes = {n["id"]: n for n in client.get("/api/topology").json()["nodes"]}
        self.assertEqual((nodes[f"found:{host}"]["found"], nodes[f"found:{host}"]["site_id"]), (True, "site-a"))
        step = self.targets(client, nodes=[f"found:{host}"])["targets"]
        self.assertTrue(step)
        target = step[0]
        body = {"host": host, "port": target["port"], "address": target["address"]}
        self.assertEqual(client.post("/api/explore/probe", json={**body, "address": "203.0.113.250"}).status_code, 404)
        r = client.post("/api/explore/probe", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        entry = r.json()["entry"]
        self.assertEqual(entry["via"], {"host": host, "port": target["port"]})
        data = client.get("/api/topology?site=site-a").json()
        self.assertIn((f"found:{host}", f"found:{target['address']}"), [(l["a"], l["b"]) for l in data["links"]])
        self.assertNotIn(target["address"], [d["address"] for d in data["devices"]])
        self.assertEqual(client.get("/api/switches/sw-1").status_code, 200)
        self.assertEqual(sum(self.shown(client).values(), []), ["sw-1", "sw-2"])        # nothing added

    def test_map_shows_found_devices_to_discoverers_only(self):
        client = self.begin(admin=True)
        self.discover(client)
        self.cfg.admins, self.cfg.discovery_users = (), ()
        self.assertFalse([n for n in client.get("/api/topology").json()["nodes"] if n.get("found")])


class DismissTest(Base):
    def test_not_offered_again_until_an_administrator_restores_it(self):
        client = self.begin(admin=True)
        host = self.discover(client)
        nodes = [f"found:{host}"]
        step = client.post("/api/explore/targets", json={"nodes": nodes}).json()["targets"]
        away = step[0]["address"]
        url = "/api/explore/dismiss"
        self.assertEqual(client.post(url, json={"address": away}, headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(client.post(url, json={"address": "198.51.100.9"}).status_code, 422)
        self.assertEqual(client.post(url, json={"address": away, "name": "other"}).status_code, 200)
        plan = client.post("/api/explore/targets", json={"nodes": nodes}).json()
        self.assertNotIn(away, [t["address"] for t in plan["targets"]])
        self.assertEqual(plan["dismissed"], 1)
        self.assertEqual([d["host"] for d in client.get("/api/sites").json()["dismissed"]], [away])
        self.assertEqual(client.post(f"/api/explore/dismissed/{away}/restore").status_code, 200)
        self.assertEqual(client.post(f"/api/explore/dismissed/{away}/restore").status_code, 404)
        plan = client.post("/api/explore/targets", json={"nodes": nodes}).json()
        self.assertIn(away, [t["address"] for t in plan["targets"]])

    def test_the_row_of_the_discovered_list_goes(self):
        client = self.begin(admin=True)
        host = self.discover(client)
        self.assertEqual(client.post("/api/explore/dismiss", json={"address": host}).status_code, 200)
        self.assertEqual(client.get("/api/discovered").json()["entries"], [])

    def test_the_list_is_for_administrators(self):
        client = self.begin()                                # may discover, is no administrator
        host = self.discover(client)
        self.assertEqual(client.post("/api/explore/dismiss", json={"address": host}).status_code, 200)
        self.assertNotIn("dismissed", client.get("/api/sites").json())
        self.assertEqual(client.post(f"/api/explore/dismissed/{host}/restore").status_code, 403)


class ProxyHostTest(Base):
    def test_forwarded_host_counts_from_a_trusted_proxy_only(self):
        client = self.begin(admin=True)
        headers = {"Origin": "https://overview.example.org", "X-Forwarded-Host": "overview.example.org"}
        self.assertEqual(client.post("/api/explore/targets", json={}, headers=headers).status_code, 403)
        from fastapi.testclient import TestClient
        proxy = TestClient(client.app, base_url="http://testserver", client=("198.51.100.1", 1))
        forwarded = {**headers, "X-Forwarded-For": "192.0.2.50"}
        cookies = {"Cookie": f"session={client.cookies.get('session')}"}
        post = lambda extra: proxy.post("/api/explore/targets", json={}, headers={**forwarded, **cookies, **extra}).status_code
        self.assertEqual(post({}), 200)
        self.assertEqual(post({"Origin": "https://evil.example"}), 403)


class SwitchOrNotTest(unittest.TestCase):
    def test_is_switch(self):
        from switch_overview.models import detect_model, is_switch
        for descr in ("Example 48-port managed switch", "M4250-10G2XF-PoE+ (demo)",
                      "Some Vendor 24-Port Gigabit Smart Switch", "L2 switching platform"):
            self.assertTrue(is_switch(detect_model(descr), descr), descr)
        for descr in ("Linux host 6.1.0 x86_64", "RouterOS CCR2004", "Hardware: Intel64 - Software: Windows",
                      "Open vSwitch on a hypervisor", ""):
            self.assertFalse(is_switch(detect_model(descr), descr), descr)


class ScanTest(Base):
    def run_scan(self, client, network):
        r = client.post("/api/scan", json={"network": network})
        self.assertEqual(r.status_code, 200, r.text)
        for _ in range(200):
            job = client.get("/api/scan").json()["job"]
            if not job["running"]:
                return job
            time.sleep(0.02)
        self.fail("the scan did not end")

    def test_scan(self):
        client = self.begin(admin=True)
        job = self.run_scan(client, "203.0.113.0/29")
        self.assertEqual((job["total"], job["done"], len(job["found"])), (6, 6, 6))
        self.assertEqual(sorted(self.probes), [f"203.0.113.{n}" for n in range(1, 7)])
        entries = client.get("/api/discovered").json()["entries"]
        self.assertEqual((len(entries), {e["added"] for e in entries}), (6, {False}))
        self.assertEqual(sum(self.shown(client).values(), []), ["sw-1", "sw-2"])
        self.assertEqual({(e["scanned"], e["seen_on"]) for e in entries}, {(True, None)})

    def test_a_scan_replaces_no_sighting(self):
        self.begin(admin=True)
        store = Store(self.cfg.database)
        def save(seen_on, port):
            store.discovered_save("203.0.113.9", "n", "m", "d", seen_on, port, "defaults", 1.0)
            row = next(r for r in store.discovered_all() if r["host"] == "203.0.113.9")
            return row["seen_on"], row["seen_port"]
        self.assertEqual(save("(scan)", 0), ("(scan)", 0))
        self.assertEqual(save("sw-1", 3), ("sw-1", 3))
        self.assertEqual(save("(scan)", 0), ("sw-1", 3))

    def test_scan_limits(self):
        client = self.begin(admin=True)
        for bad in ("192.0.2.0/29", "203.0.112.0/23", "nonsense", "2001:db8::/120"):
            self.assertEqual(client.post("/api/scan", json={"network": bad}).status_code, 422, bad)
        self.cfg.discovery_networks = ("10.0.0.0/8",)
        self.assertEqual(client.post("/api/scan", json={"network": "10.0.0.0/21"}).status_code, 422)
        self.assertEqual(client.post("/api/scan", json={"network": "10.0.0.0/30"},
                                     headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.probes, [])

    def test_scan_is_for_administrators(self):
        client = self.begin()
        self.assertEqual(client.get("/api/scan").status_code, 403)
        self.assertEqual(client.post("/api/scan", json={"network": "203.0.113.0/30"}).status_code, 403)
        self.assertEqual(self.probes, [])


class HealthTest(Base):
    def test_health_counts_what_the_user_sees_and_is_no_activity(self):
        client = self.begin(admin=True)
        first = client.get("/api/health").json()
        self.assertEqual((first["switches"], first["offline"]), (2, 0))
        store = Store(self.cfg.database)
        store.save_error("sw-1", time.time(), "no answer")
        health = client.get("/api/health").json()
        self.assertEqual((health["switches"], health["offline"], health["warnings"]), (2, 1, []))
        store.save_error("sw-2", time.time(), "no answer")
        self.assertEqual(client.get("/api/health").json()["waiting"], 0)
        def last_seen():
            return store._db.execute("SELECT max(last_seen) FROM sessions").fetchone()[0]
        store._db.execute("UPDATE sessions SET last_seen=?", (time.time() - 600,))
        before = last_seen()
        client.get("/api/health?active=true")
        self.assertEqual(last_seen(), before)
        client.cookies.clear()
        self.assertEqual(client.get("/api/health").status_code, 401)


class StatusTest(Base):
    def test_page_is_for_administrators(self):
        client = self.begin()
        self.assertEqual(client.get("/api/status").status_code, 403)
        self.assertEqual(client.get("/api/health").json()["warnings"], [])

    def test_figures(self):
        client = self.begin(admin=True)
        client.post("/api/login", json={"username": "alice", "password": "wrong-password"})
        for switch in ("sw-1", "sw-2"):
            client.get(f"/api/switches/{switch}")
        logging.getLogger("switch_overview.test").error("something broke")
        data = client.get("/api/status").json()
        self.assertEqual(len(data["polling"]["switches"]), 2)
        self.assertTrue(all(s["seconds"] is not None for s in data["polling"]["switches"]))
        self.assertEqual((data["access"]["sessions"], data["access"]["failed"]), (1, 1))
        self.assertEqual(data["access"]["certificate"], {"mode": "off", "expires": None})
        self.assertIn("something broke", [e["text"] for e in data["app"]["errors"]])
        self.assertGreater(data["app"]["database"], 0)
        self.assertGreater(data["host"]["memory_total"], 0)

    def test_warnings(self):
        client = self.begin(admin=True)
        full = dict(status.demo_host(), disk=4.0, memory=95.0)
        with mock.patch.object(status, "demo_host", return_value=full), \
                mock.patch.object(status, "certificate", return_value={"mode": "files", "expires": time.time() + 86400 * 3.5}):
            warnings = client.get("/api/health").json()["warnings"]
        self.assertEqual(warnings, ["Disk almost full: 4 % free", "Little memory left: 5 % available",
                                    "The certificate expires in 3 days"])

    def test_a_week_of_samples(self):
        self.begin(admin=True)
        store = Store(self.cfg.database)
        for when in (1000.0, 2000.0, 1000.0 + status.KEEP_S + 1):
            store.sample_add(when, 1.0, 2.0, None, status.KEEP_S)
        self.assertEqual([r[0] for r in store.samples(0)], [2000.0, 1000.0 + status.KEEP_S + 1])
        self.assertEqual(status.round_seconds([30.0, 1.0, 1.0], 8), 30.0)
        self.assertEqual(status.round_seconds([5.0] * 60, 8), 37.5)
        self.assertIsNone(status.round_seconds([], 8))


class AddedNetworkTest(Base):
    def scan(self, client, network, **more):
        return client.post("/api/scan", json={"network": network, **more})

    def test_add_a_private_subnet_and_remove_it(self):
        client = self.begin(admin=True)
        self.assertEqual(self.scan(client, "10.1.1.0/30").status_code, 422)             # not without "add"
        r = self.scan(client, "10.1.1.0/30", add=True)
        self.assertEqual((r.status_code, r.json()["added"]), (200, ["10.1.1.0/30"]), r.text)
        self.assertIn("10.1.1.0/30", r.json()["networks"])
        client.delete("/api/scan")
        self.restart(client)
        self.assertEqual(client.get("/api/scan").json()["added"], ["10.1.1.0/30"])
        forget = lambda n: client.post("/api/scan/forget", json={"network": n})
        self.assertEqual(forget("203.0.113.0/24").status_code, 404)                     # config.yaml stays
        self.assertEqual(forget("10.1.1.0/30").json()["added"], [])
        self.assertEqual(self.scan(client, "10.1.1.0/30").status_code, 422)

    def test_limits(self):
        client = self.begin(admin=True)
        for network in ("8.8.8.0/24", "198.51.100.0/24", "10.0.0.0/8", "127.0.0.0/24", "fd00::/64", "nonsense"):
            self.assertEqual(self.scan(client, network, add=True).status_code, 422, network)
        self.assertEqual(client.post("/api/scan", json={"network": "10.1.1.0/30", "add": True},
                                     headers={"Origin": "https://evil.example"}).status_code, 403)
        self.cfg.discovery_networks = ()                                                # discovery is off
        self.assertEqual(self.scan(client, "10.1.1.0/30", add=True).status_code, 422)
        self.assertEqual(client.get("/api/scan").json()["added"], [])

    def test_only_administrators(self):
        client = self.begin()
        self.assertEqual(self.scan(client, "10.1.1.0/30", add=True).status_code, 403)
        self.assertEqual(client.post("/api/scan/forget", json={"network": "10.1.1.0/30"}).status_code, 403)


class RobustnessTest(Base):
    def test_a_failing_transaction_is_rolled_back(self):
        client = self.begin(admin=True)
        store = Store(self.cfg.database)
        with self.assertRaises(Exception):
            store.order_set([("switch", "a", 1), ("switch",)])
        store.order_set([("switch", "b", 2)])                  # no transaction was left open
        self.assertEqual(store.order_get(), {("switch", "b"): 2})
        self.assertEqual(client.get("/api/sites").status_code, 200)


class ConfigEditTest(unittest.TestCase):
    def helper(self):
        path = Path(__file__).resolve().parents[1] / "deploy" / "setup_helper.py"
        spec = importlib.util.spec_from_file_location("setup_helper", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_snmp_change_keeps_port_and_timeout(self):
        helper = self.helper()
        with tempfile.TemporaryDirectory() as tmp:
            old, new = Path(tmp, "a.yaml"), Path(tmp, "b.yaml")
            old.write_text("snmp_defaults: {community: placeholder, port: 1161, timeout: 5}\nsites: []\n")
            new.touch()
            env = {"SO_SNMP_VERSION": "3", "SO_V3_USER": "monitor"}
            with mock.patch.dict("os.environ", env):
                helper.change(str(old), str(new))
            self.assertEqual(yaml.safe_load(new.read_text())["snmp_defaults"],
                             {"version": 3, "user": "monitor", "port": 1161, "timeout": 5})

    def test_one_setting_changes_and_the_rest_stays(self):
        edit = self.helper().set_value
        text = "# mine\nweb:\n  listen: 0.0.0.0   # all\n  allowed_clients:\n  - 192.0.2.0/24\n# end\nsites: []\n"
        for keys, value in ((("web", "allowed_clients"), ["198.51.100.0/24"]), (("web", "trusted_proxies"), ["192.0.2.7"]),
                            (("discovery", "networks"), ["192.0.2.0/24"]), (("web", "tls", "hostnames"), ["a"])):
            new = edit(text, keys, value)
            node = yaml.safe_load(new)
            for key in keys:
                node = node[key]
            self.assertEqual(node, value, keys)
            for kept in ("# mine", "# all", "# end"):
                self.assertIn(kept, new, keys)
        with self.assertRaises(ValueError):                 # written in one line: not guessed at
            edit("web: {listen: x}\n", ("web", "allowed_clients"), ["192.0.2.1"])


if __name__ == "__main__":
    unittest.main()


class SubsiteTest(Base):
    def sites(self, client):
        return {s["id"]: (s["parent"], s["label"]) for s in client.get("/api/sites").json()["sites"]}

    def create(self, client, name, parent=""):
        return client.post("/api/sites", json={"name": name, "parent": parent})

    def under(self, client, site, parent):
        return client.post(f"/api/sites/{site}/parent", json={"parent": parent}).status_code

    def test_structure(self):
        client = self.begin(admin=True)
        self.assertEqual(self.create(client, "AVB").json(), {"site_id": "avb"})
        self.assertEqual(self.create(client, "avb").status_code, 409)
        self.assertEqual(self.create(client, "Hall", "avb").json(), {"site_id": "hall"})
        self.assertEqual(self.under(client, "site-a", "avb"), 200)               # one from config.yaml
        self.assertEqual(self.create(client, "Deeper", "hall").status_code, 422)  # one level only
        self.assertEqual(self.under(client, "avb", "hall"), 422)
        self.assertEqual(self.under(client, "avb", "avb"), 422)
        self.assertEqual(self.under(client, "hall", "nope"), 404)
        self.restart(client)
        self.assertEqual(self.sites(client)["site-a"], ("avb", "AVB › Site A"))
        self.assertEqual(self.sites(client)["hall"], ("avb", "AVB › Hall"))     # empty sites stay
        topology = client.get("/api/topology?site=avb").json()
        self.assertEqual(sorted(n["id"] for n in topology["nodes"] if not n["external"] and not n.get("found")),
                         ["sw-1", "sw-2"])
        client.get("/api/switches/sw-1")
        self.assertTrue(client.post("/api/explore/targets", json={"site": "avb"}).json()["targets"])
        self.assertEqual(client.delete("/api/sites/avb").status_code, 200)
        self.assertEqual({k: v[0] for k, v in self.sites(client).items()}, {"site-a": "", "hall": ""})

    def test_only_administrators(self):
        client = self.begin()
        self.assertEqual(self.create(client, "AVB").status_code, 403)
        self.assertEqual(self.under(client, "site-a", ""), 403)

    def test_access_to_a_site_includes_its_subsites(self):
        from switch_overview import roles
        client = self.begin(admin=True)
        self.create(client, "AVB")
        self.under(client, "site-a", "avb")

        class Grants:
            def __init__(self, site):
                self.site = site

            def sites_of(self, *_):
                return set()

            def grants_of(self, *_):
                return [(["switches"], self.site)]

        def of(site):
            user = {"source": "local", "username": "bob", "groups": []}
            return roles.permissions(user, self.cfg, Grants(site), lambda *_: False)

        sites, rights = of("avb")
        self.assertEqual((sites, rights["switches"], rights["discover"]), ({"avb", "site-a"}, {"avb", "site-a"}, set()))
        self.assertEqual(of("site-a")[0], {"site-a"})                    # not upwards


class SeveralSitesTest(Base):
    def show_in(self, client, switch, sites):
        return client.post(f"/api/switches/{switch}/sites", json={"sites": sites}).status_code

    def test_shown_in_both(self):
        client = self.begin(admin=True)
        client.post("/api/sites", json={"name": "AVB", "parent": ""})
        self.assertEqual(self.show_in(client, "sw-1", ["avb"]), 200)
        self.assertEqual(self.show_in(client, "sw-1", ["nope"]), 422)
        self.restart(client)
        self.assertEqual(self.shown(client)["avb"], ["sw-1"])
        self.assertIn("sw-1", self.shown(client)["site-a"])
        listed = next(s for s in client.get("/api/sites").json()["sites"] if s["id"] == "avb")["switches"][0]
        self.assertEqual((listed["guest"], [s["id"] for s in listed["in_sites"]]), (True, ["site-a", "avb"]))
        nodes = client.get("/api/topology?site=avb").json()["nodes"]
        self.assertEqual([n["id"] for n in nodes if not n["external"] and not n.get("found")], ["sw-1"])
        self.assertEqual([n["id"] for n in nodes].count("sw-1"), 1)
        self.assertEqual(client.delete("/api/sites/avb").status_code, 200)       # takes the mark along
        self.assertNotIn("avb", self.shown(client))

    def test_only_administrators(self):
        client = self.begin()
        self.assertEqual(self.show_in(client, "sw-1", []), 403)

    def test_seen_there_but_managed_at_home_only(self):
        from switch_overview import access, roles
        client = self.begin(admin=True)
        client.post("/api/sites", json={"name": "AVB", "parent": ""})
        self.show_in(client, "sw-1", ["avb"])
        user = {"admin": False, "sites": {"avb"}, "rights": {"switches": {"avb"}}}
        seen = access.view(self.cfg, user)
        sw = seen.switch("sw-1")
        self.assertEqual((sw.site_id, sw.also), ("avb", ()))                  # the home site is not told
        self.assertEqual([s.id for s in seen.sites], ["avb"])
        self.assertIsNone(access.view(self.cfg, roles.narrowed(user, "switches")).switch("sw-1"))
        self.assertEqual(self.cfg.switch("sw-1").site_id, "site-a")           # the real one is untouched
        self.assertEqual(self.cfg.site("avb").switches, [])
