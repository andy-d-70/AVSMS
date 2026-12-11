"""Viewers see only the sites selected for them - through every route (no network)."""
import json
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from switch_overview import auth, config, demo
from switch_overview.store import Store
from switch_overview.web import create_app

from .test_web import PW

# nothing of this may reach a user who is not allowed to see site "Vault"
SECRETS = ("vault", "198.51.100.", "hidden-core", "secretpanel", "secret-alias", "-777-", "cam-in-vault")


async def poll(sw):
    snap = await demo.poll_switch(sw)
    for port in snap["ports"]:
        port["neighbors"] = []
        port.update(alias="", tagged=[], untagged=[1])
    snap["vlans"] = {"1": "default"}
    first, second = snap["ports"][0], snap["ports"][1]
    if sw.host.startswith("198.51.100."):
        snap["sys"]["name"] = "hidden-core"
        snap["vlans"]["777"] = "x-777-x"
        first.update(alias="secret-alias", tagged=[777],
                     neighbors=[{"sys_name": "open-core", "port_id": "0/1", "address": "192.0.2.1"}])
        second.update(neighbors=[{"sys_name": "cam-in-vault", "port_id": "eth0"}])
    else:
        snap["sys"]["name"] = "open-core"
        # one port with a hidden and an ordinary neighbor: only the hidden one goes
        first.update(neighbors=[{"sys_name": "hidden-core", "port_id": "0/1", "address": "198.51.100.1",
                                 "port_desc": "secretpanel"}, {"sys_name": "Laptop", "address": "192.0.2.78"}])
        second.update(neighbors=[{"sys_name": "Hidden-Core", "port_id": "0/2"}])      # by name only
        snap["ports"][2]["neighbors"] = [{"sys_name": "Desk", "port_id": "eth0", "address": "192.0.2.77"}]
    return snap


class AccessTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        htp = os.path.join(tmp.name, "htpasswd")
        for name in ("boss", "vera"):
            auth.set_htpasswd_user(htp, name, PW, rounds=4)
        self.cfg = config.parse({
            "demo": True, "database": os.path.join(tmp.name, "t.db"), "admins": ["boss"],
            "web": {"secure_cookies": False, "allowed_clients": ["192.0.2.0/24"]}, "auth": {"htpasswd": htp},
            "discovery": {"users": ["vera"], "networks": ["203.0.113.0/24"]},
            "sites": [{"name": "Open", "switches": [{"name": "Front", "host": "192.0.2.1"}]},
                      {"name": "Vault", "switches": [{"name": "Vault Core", "host": "198.51.100.1"}]}]})
        app = create_app(self.cfg, poll_fn=poll)
        self.boss = TestClient(app, base_url="http://testserver", client=("192.0.2.50", 1))
        self.boss.__enter__()
        self.addCleanup(self.boss.__exit__, None, None, None)
        self.vera = TestClient(app, base_url="http://testserver", client=("192.0.2.50", 1))
        for client, name in ((self.boss, "boss"), (self.vera, "vera")):
            self.assertEqual(client.post("/api/login", json={"username": name, "password": PW}).status_code, 200)
        for sid in ("front", "vault-core"):
            self.boss.get(f"/api/switches/{sid}")                       # poll both
        self.assertEqual(self.boss.post("/api/security/features/htpasswd/vera", json={"features": ["vendors", "inventory"]}).status_code, 200)
        store = Store(self.cfg.database)               # a view saved for everyone by an older version
        self.addCleanup(store.close)
        store.layout_set("", {"positions": {"front": [1, 2], "vault-core": [3, 4]}, "view": [0, 0, 9, 9]})

    def grant(self, sites):
        r = self.boss.post("/api/users/htpasswd/vera", json={"role": "viewer", "own_password": PW, "sites": sites})
        self.assertEqual(r.status_code, 200, r.text)

    def everything(self, client):
        paths = ("/api/me", "/api/sites", "/api/switches/front", "/api/topology", "/api/topology?site=open",
                 "/api/vlans", "/api/vlans/1", "/api/devices", "/api/discovered", "/api/health",
                 "/api/switches/front/devices", "/api/vendors?q=a", "/api/vendors?by=neighbour&q=a", "/api/vendors", "/api/lists",
                 "/api/inventory", "/api/inventory/devices")
        return " ".join(json.dumps(client.get(p).json()) for p in paths).casefold()

    def test_nothing_until_selected(self):
        self.assertEqual(self.vera.get("/api/sites").json()["sites"], [])
        self.assertEqual(self.vera.get("/api/switches/front").status_code, 404)
        self.assertEqual(self.vera.get("/api/devices").json()["items"], [])
        self.assertEqual(self.vera.get("/api/vlans").json()["vlans"], [])
        self.assertEqual(self.vera.get("/api/topology").json()["nodes"], [])

    def test_only_selected_site(self):
        self.grant(["open", "no-such-site"])
        text = self.everything(self.vera)
        for secret in SECRETS:
            self.assertNotIn(secret, text)
        self.assertIn("192.0.2.77", text)                       # an ordinary neighbor stays
        self.assertIn("192.0.2.78", text)
        self.assertIn("secretpanel", self.everything(self.boss))     # the test would see a leak
        for path in ("/api/switches/vault-core", "/api/topology?site=vault"):
            self.assertEqual(self.vera.get(path).status_code, 404, path)
        self.assertEqual(self.vera.get("/api/vlans/777").status_code, 404)
        layout = self.vera.get("/api/topology").json()["layout"]
        self.assertEqual((list(layout["positions"]), layout["view"]), (["front"], None))
        users = {u["username"]: u["sites"] for u in self.boss.get("/api/users").json()["users"]}
        self.assertEqual(users["vera"], ["open"])

    def test_newer_endpoints_stay_inside_too(self):
        self.grant(["open"])
        for path in ("/api/topology?site=open&site=vault", "/api/switches/vault-core?live=true",
                     "/api/switches/vault-core/devices"):
            self.assertEqual(self.vera.get(path).status_code, 404, path)
        body = {"problem": "Fan 1: failed", "ack": True}
        for sid in ("front", "vault-core"):                     # looking is not enough
            self.assertEqual(self.vera.post(f"/api/switches/{sid}/problems", json=body).status_code, 403)
        self.assertEqual(self.boss.post("/api/switches/front/problems", json=body).status_code, 409)   # not reported
        self.assertEqual(self.vera.delete("/api/vlan-colors?vlan=1").status_code, 403)

    def test_changes_stay_inside(self):
        self.grant(["open"])
        for url in ("1/discover?address=198.51.100.1", "2/discover"):      # neighbors in the hidden site
            self.assertEqual(self.vera.post(f"/api/switches/front/ports/{url}").status_code, 404)
        self.assertEqual(self.vera.post("/api/switches/vault-core/ports/2/discover").status_code, 404)
        self.assertEqual(self.vera.post("/api/sites/vault", json={"name": "x"}).status_code, 404)
        self.assertEqual(self.vera.delete("/api/sites/vault").status_code, 404)
        check = {"address": "203.0.113.5", "snmp_from": "vault-core"}
        self.assertEqual(self.vera.post("/api/discovered/check", json=check).status_code, 422)
        self.assertEqual(self.vera.get("/api/users").status_code, 403)
        # a switch an admin put into the hidden site is invisible and untouchable
        self.boss.post("/api/discovered/check", json={"address": "203.0.113.9", "snmp_from": "@defaults"})
        url = "/api/discovered/203.0.113.9"
        r = self.boss.post(f"{url}/add", json={"name": "N", "site": "existing", "site_id": "vault"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.vera.get("/api/discovered").json()["entries"], [])
        for call in (self.vera.post(f"{url}/move", json={"site": "existing", "site_id": "open"}),
                     self.vera.post(f"{url}/dns"), self.vera.delete(url)):
            self.assertEqual(call.status_code, 404)
        # not added: she may add it to her own site, not to a hidden or a new one
        self.boss.delete(url)
        self.boss.post("/api/discovered/check", json={"address": "203.0.113.10", "snmp_from": "@defaults"})
        add = "/api/discovered/203.0.113.10/add"
        self.assertEqual(self.vera.post(add, json={"name": "N", "site": "existing", "site_id": "vault"}).status_code, 422)
        self.assertEqual(self.vera.post(add, json={"name": "N", "site": "new", "site_name": "Vault"}).status_code, 403)
        self.assertEqual(self.vera.post(add, json={"name": "N", "site": "existing", "site_id": "open"}).status_code, 200)

    def test_grants_do_not_outlive_a_site(self):
        self.boss.post("/api/discovered/check", json={"address": "203.0.113.9", "snmp_from": "@defaults"})
        url = "/api/discovered/203.0.113.9"
        new = {"name": "N", "site": "new", "site_name": "Roof"}
        self.boss.post(f"{url}/add", json=new)
        self.grant(["roof"])
        self.assertEqual([s["id"] for s in self.vera.get("/api/sites").json()["sites"]], ["roof"])
        self.boss.post(f"{url}/move", json={"site": "existing", "site_id": "open"})     # Roof is gone
        self.boss.post(f"{url}/move", json={"site": "new", "site_name": "Roof"})        # a new one
        self.assertEqual(self.vera.get("/api/sites").json()["sites"], [])


    def test_moving_respects_visibility(self):
        move = lambda sid, **body: self.vera.post(f"/api/switches/{sid}/move", json=body)
        self.grant(["open"])
        self.assertEqual(move("vault-core", site="existing", site_id="open").status_code, 404)   # unseen switch
        self.assertEqual(move("front", site="existing", site_id="vault").status_code, 422)       # unseen site
        self.assertEqual(move("front", site="new", site_name="Mine").status_code, 403)           # admins only
        # moved into a hidden site, a switch disappears for her, on every route
        self.assertEqual(self.boss.post("/api/switches/front/move",
                                        json={"site": "existing", "site_id": "vault"}).status_code, 200)
        self.assertEqual(self.vera.get("/api/switches/front").status_code, 404)
        self.assertNotIn("front", json.dumps(self.vera.get("/api/sites").json()["sites"]).lower())
        self.assertEqual(self.vera.get("/api/devices").json()["items"], [])
        # a hidden original site is not mentioned
        self.grant(["vault"])
        self.assertIsNone(self.vera.get("/api/switches/front").json()["home"])


if __name__ == "__main__":
    unittest.main()
