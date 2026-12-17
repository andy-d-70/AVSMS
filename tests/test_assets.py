import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from switch_overview import auth, config, demo, snmp
from switch_overview.store import Store
from switch_overview.web import create_app

PW = "correct-horse-battery"



class HardwareTest(unittest.TestCase):
    def test_chassis_wins_and_version_from_description(self):
        w = {snmp.ENT_CLASS: {"1": 9, "2": 3}, snmp.ENT_SERIAL: {"1": b"MODULE1", "2": b"CHASSIS1"}}
        sysv = {snmp.SYS_DESCR: b"M4250 AV Line, 1.2.3.4, 1.0.0.1", snmp.BRIDGE_ADDRESS: bytes([2, 0, 0, 0, 0, 1])}
        self.assertEqual(snmp.hardware(sysv, w), {"serial": "CHASSIS1", "firmware": "1.2.3.4", "boot": "1.0.0.1", "mac": "02:00:00:00:00:01"})

    def test_nothing_told(self):
        self.assertEqual(snmp.hardware({snmp.BRIDGE_ADDRESS: ""}, {}), {})


class VendorTest(unittest.TestCase):
    def test_vendor_from_what_the_device_reports(self):
        from switch_overview import assets
        self.assertEqual(assets.vendor_of("M4250-8G2XF-PoE+", None), "NETGEAR")
        self.assertEqual(assets.vendor_of("M4250-8G2XF-PoE+", "switch"), "NETGEAR")
        self.assertEqual(assets.vendor_of("RouterOS", "router"), "MikroTik")
        self.assertEqual(assets.vendor_of("pfSense", "router"), "pfSense")
        self.assertEqual(assets.vendor_of("Something", "router"), "")      # an unknown router: Other
        self.assertEqual(assets.vendor_of("", None), "")                   # never answered


class RowsTest(unittest.TestCase):
    def test_store_rows(self):
        store = Store(":memory:")
        store.save_ok("a", 100.0, {"model": "M", "hw": {"serial": "S"}, "sys": {"uptime_s": 5}, "ports": []})
        store.save_error("b", 100.0, "timeout")
        rows = store.inventory_rows()
        self.assertEqual((rows["a"]["serial"], rows["a"]["uptime_s"], rows["a"]["mac"]), ("S", 5, None))
        self.assertEqual((rows["b"]["error"], rows["b"]["model"]), ("timeout", None))
        store.save_ok("r", 100.0, {"model": "RouterOS", "kind": "router", "interfaces": []})
        self.assertEqual(store.inventory_rows()["r"]["kind"], "router")
        store.close()


class EndpointTest(unittest.TestCase):
    def test_admins_only_and_details_for_viewers(self):
        with tempfile.TemporaryDirectory() as tmp:
            htp = os.path.join(tmp, "htpasswd")
            for name in ("boss", "viewer"):
                auth.set_htpasswd_user(htp, name, PW, rounds=4)
            cfg = config.parse({
                "demo": True, "database": os.path.join(tmp, "t.db"), "admins": ["boss"],
                "web": {"secure_cookies": False, "allowed_clients": ["192.0.2.0/24"]},
                "auth": {"htpasswd": htp, "otp": "off"},
                "sites": [{"name": "Site A", "switches": [{"name": "SW 1", "host": "192.0.2.1"}]}]})
            app = create_app(cfg, poll_fn=demo.poll_switch)

            def client(user):
                c = TestClient(app, base_url="http://testserver", client=("192.0.2.50", 50000))
                self.assertEqual(c.post("/api/login", json={"username": user, "password": PW}).status_code, 200)
                return c

            with TestClient(app):
                self.assertEqual(client("viewer").get("/api/inventory").status_code, 403)
                boss = client("boss")
                sw = boss.get("/api/inventory").json()["switches"][0]
                detail = boss.get(f"/api/switches/{sw['id']}").json()          # polls it
                self.assertTrue(detail["data"]["hw"]["serial"])
                row = boss.get("/api/inventory").json()["switches"][0]
                self.assertEqual((row["serial"], row["state"], row["site"]), (detail["data"]["hw"]["serial"], "online", "Site A"))


if __name__ == "__main__":
    unittest.main()
