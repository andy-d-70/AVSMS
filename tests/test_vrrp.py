"""Failover pairs of routers, shared (VRRP) addresses and the address a neighbour is asked at (python -m unittest -v)."""
import time
import unittest
from dataclasses import replace

from switch_overview import neighbors, topology

from .test_routers import Base

ORIGIN = {"origin": "https://localhost"}


class AskAddressTest(Base):
    def test_a_router_announcing_a_link_address_is_asked_in_the_management_network(self):
        self.cfg.discovery_networks = ("192.0.2.0/24", "198.51.100.0/24")
        lldp = {"address": "198.51.100.2", "chassis": "02:00:00:00:00:01"}
        known = {"020000000001": ["198.51.100.2", "192.0.2.3"]}
        self.assertEqual(neighbors.ask_address(self.cfg, "192.0.2.1", lldp, known), "192.0.2.3")
        self.assertEqual(neighbors.ask_address(self.cfg, "192.0.2.1", lldp, {}), "198.51.100.2")
        self.assertEqual(neighbors.ask_address(self.cfg, "192.0.2.1", {**lldp, "address": "192.0.2.4"}, known), "192.0.2.4")
        self.cfg.discovery_networks = ()
        self.cfg.discovery_added = []
        if not self.cfg.allowed_networks():             # never an address that may not be probed
            self.assertEqual(neighbors.ask_address(self.cfg, "192.0.2.1", lldp, known), "198.51.100.2")


class PairTest(Base):
    def test_shared_addresses_are_remembered_and_forgotten(self):
        from switch_overview.store import Store
        store = Store(self.cfg.database)
        shared = {"kind": "router", "interfaces": [{"mac": "00:00:5e:00:01:07", "ips": ["192.0.2.254/24"]}]}
        store.save_ok("gate", time.time(), shared)
        self.assertEqual(store.virtual_addresses(), {"192.0.2.254"})
        store.save_ok("gate", time.time(), {"kind": "router", "interfaces": [{"mac": "02:00:00:00:00:09", "ips": ["192.0.2.254/24"]}]})
        self.assertEqual(store.virtual_addresses(), set())
        store.save_ok("gate", time.time(), shared)
        store.save_ok("gate", time.time(), {"kind": "router", "interfaces": []})       # VRRP taken off the router
        self.assertEqual(store.virtual_addresses(), set())

    def test_the_backup_is_set_by_an_administrator_and_shown(self):
        second = replace(self.cfg.switch("gate"), id="gate-2", name="gate-2", host="192.0.2.10")
        self.cfg.sites[0].switches.append(second)
        self.cfg._by_id[second.id] = second
        c = self.client()
        send = lambda body, who=c: who.post("/api/router-pairs", json=body, headers=ORIGIN).status_code
        self.assertEqual(send({"router_id": "gate", "backup_id": "gate"}), 422)
        self.assertEqual(send({"router_id": "gate", "backup_id": "sw-1"}), 404)
        self.assertEqual(send({"router_id": "gate", "backup_id": "gate-2"}, self.client("viewer")), 403)
        self.assertEqual(send({"router_id": "gate", "backup_id": "gate-2"}), 200)
        roles = {r["id"]: r["vrrp"] for r in c.get("/api/sites").json()["sites"][0]["routers"]}
        self.assertEqual(roles["gate"], {"role": "master", "with": "gate-2"})
        self.assertEqual(roles["gate-2"]["role"], "backup")
        self.assertEqual(c.get("/api/switches/gate-2").json()["vrrp"]["with"], "gate")
        nodes = {n["id"]: n for n in c.get("/api/topology").json()["nodes"]}
        self.assertEqual(nodes["gate"]["vrrp"]["role"], "master")
        self.assertEqual(send({"router_id": "gate-2", "backup_id": ""}), 200)
        self.assertEqual(topology.vrrp_roles(self.cfg, []), {})
        self.assertIsNone(c.get("/api/switches/gate").json()["vrrp"])


if __name__ == "__main__":
    unittest.main()
