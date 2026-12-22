import os
import tempfile
import unittest
from unittest import mock

from switch_overview import config, inventory, snmp, snmpown, snmptest, status

from tests import test_security

CFG = {"snmp_defaults": {"community": "test-only"}, "discovery": {"networks": ["192.0.2.0/24"]}, "sites": [{"name": "Hall", "switches": [
    {"name": "sw-1", "host": "192.0.2.1"}, {"name": "sw-2", "host": "192.0.2.2"}]}]}
V3 = {"version": "3", "user": "reader", "auth_protocol": "SHA256", "auth_key": "test-auth-key",
      "priv_protocol": "AES", "priv_key": "test-priv-key"}


class WrittenTest(unittest.TestCase):
    def test_disk_writes_are_read_from_the_kernel_counter(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("wchar: 7\nwrite_bytes: 4096\ncancelled_write_bytes: 0\n")
        self.addCleanup(os.unlink, f.name)
        self.assertEqual(status.bytes_written(f.name), 4096)
        self.assertIsNone(status.bytes_written(f.name + ".none"))


class CredsTest(unittest.TestCase):
    def test_empty_secrets_keep_the_ones_in_use(self):
        cfg = config.parse(CFG)
        old = cfg.switch("sw-1").snmp
        self.assertEqual(snmpown.creds_of(old, {"version": "2c", "community": ""}).community, "test-only")
        v3 = snmpown.creds_of(old, V3)
        kept = snmpown.creds_of(v3, {**V3, "auth_key": "", "priv_key": ""})
        self.assertEqual((kept.auth_key, kept.priv_key), ("test-auth-key", "test-priv-key"))
        with self.assertRaises(config.ConfigError):
            snmpown.creds_of(v3, {"version": "2c"})          # no community to keep

    def test_own_settings_follow_the_address_and_the_template(self):
        cfg = config.parse(CFG)
        own = {"sw-1": {"host": "192.0.2.1", "snmp": V3}, "sw-2": {"host": "192.0.2.99", "snmp": V3}}
        added = {"switch_id": "sw-3", "site_id": "hall", "site_name": "Hall", "switch_name": "sw-3",
                 "host": "192.0.2.3", "snmp_from": "sw-1", "model": "", "descr": ""}
        inventory.apply(cfg, [added], own=own)
        self.assertEqual([cfg.switch(i).snmp.version for i in ("sw-1", "sw-2", "sw-3")], ["3", "2c", "3"])
        inventory.apply(cfg, [added])
        self.assertEqual(cfg.switch("sw-1").snmp.version, "2c")


class PageTest(unittest.TestCase):
    setUp, tearDown = test_security.SecurityPageTest.setUp, test_security.SecurityPageTest.tearDown
    bare, client = test_security.SecurityPageTest.bare, test_security.SecurityPageTest.client

    def test_saved_sealed_and_never_shown(self):
        admin = self.client()
        sid = self.cfg.all_switches()[0].id
        url = f"/api/switches/{sid}/snmp"
        self.assertEqual(self.client(user="viewer").get(url).status_code, 403)
        r = admin.post(url, json={"values": V3})
        self.assertEqual(r.status_code, 200, r.text)
        d = admin.get(url).json()
        self.assertEqual((d["own"], d["version"], d["has"]["auth_key"]), (True, "3", True))
        self.assertNotIn("test-auth-key", admin.get(url).text)
        with open(self.cfg.database, "rb") as f:
            self.assertNotIn(b"test-auth-key", f.read())
        self.assertEqual(admin.post(url, json={"reset": True}).status_code, 200)
        self.assertFalse(admin.get(url).json()["own"])

    def test_refused_when_the_switch_does_not_answer(self):
        admin = self.client()
        self.cfg.demo = False
        url = f"/api/switches/{self.cfg.all_switches()[0].id}/snmp"
        with mock.patch.object(snmp, "identify", side_effect=ConnectionError("no answer")):
            r = admin.post(url, json={"values": {"version": "2c", "community": "other"}})
        self.assertEqual(r.status_code, 409)
        self.assertFalse(admin.get(url).json()["own"])

    def test_v3_only_after_a_read_and_a_write_worked(self):
        snmpown._passed.clear()
        admin = self.client()
        self.cfg.demo = False
        url = f"/api/switches/{self.cfg.all_switches()[0].id}/snmp"
        failed = [{"step": "Read", "ok": True, "detail": ""}, {"step": "Write", "ok": False, "detail": "no write access with these settings"}]
        with mock.patch.object(snmptest, "run", mock.AsyncMock(return_value=failed)):
            r = admin.post(url, json={"values": V3, "anyway": True})          # "anyway" does not skip this test
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.json()["detail"].startswith("TESTFAILED: "))
        self.assertNotIn("test-auth-key", r.text)
        self.assertFalse(admin.get(url).json()["own"])
        worked = [{"step": "Read", "ok": True, "detail": ""}, {"step": "Write", "ok": True, "detail": ""}]
        with mock.patch.object(snmptest, "run", mock.AsyncMock(return_value=worked)), \
                mock.patch.object(type(self.app.state.patch_poller()), "refresh", mock.AsyncMock()):
            r = admin.post(url, json={"values": V3})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(admin.get(url).json()["version"], "3")

    def test_the_test_button_changes_nothing(self):
        admin = self.client()
        url = f"/api/switches/{self.cfg.all_switches()[0].id}/snmp"
        r = admin.post(f"{url}/test", json={"values": V3})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(all(x["ok"] for x in r.json()["steps"]))       # demo: nobody is asked
        self.assertFalse(admin.get(url).json()["own"])
        self.assertEqual(self.client(user="viewer").post(f"{url}/test", json={"values": V3}).status_code, 403)


    def test_a_profile_can_be_applied_and_tested(self):
        admin = self.client()
        sid = self.cfg.all_switches()[0].id
        url = f"/api/switches/{sid}/snmp"
        self.assertEqual(admin.post("/api/snmp-profiles", json={"name": "Reader", "values": V3}).status_code, 200)
        listed = admin.get(url).json()["profiles"]
        self.assertEqual(listed[0], {"id": 0, "name": "Default"})
        pid = listed[1]["id"]
        self.assertTrue(all(x["ok"] for x in admin.post(f"{url}/test", json={"profile": pid}).json()["steps"]))
        self.assertEqual(admin.post(url, json={"profile": 999}).status_code, 404)
        self.assertEqual(admin.post(url, json={"profile": pid}).status_code, 200)
        self.assertEqual(admin.get(url).json()["version"], "3")
        self.assertNotIn("test-auth-key", admin.get(url).text)


    def test_a_profile_for_the_switches_of_a_site(self):
        admin = self.client()
        site = self.cfg.sites[0]
        ids = [sw.id for sw in site.switches if sw.kind == "switch"][:2]
        pid = admin.post("/api/snmp-profiles", json={"name": "Reader", "values": V3}).json()["id"]
        url = f"/api/sites/{site.id}/snmp"
        r = admin.post(url, json={"profile": pid, "switches": ids})                         # only a test
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([x["applied"] for x in r.json()["results"]], [False] * len(ids))
        self.assertFalse(admin.get(f"/api/switches/{ids[0]}/snmp").json()["own"])
        with mock.patch.object(type(self.app.state.patch_poller()), "refresh", mock.AsyncMock()):
            r = admin.post(url, json={"profile": pid, "switches": ids, "apply": True})
        self.assertTrue(all(x["applied"] for x in r.json()["results"]), r.text)
        self.assertEqual(admin.get(f"/api/switches/{ids[0]}/snmp").json()["version"], "3")
        self.assertNotIn("test-auth-key", r.text)
        self.assertEqual(admin.post(url, json={"profile": pid, "switches": ["nope"]}).status_code, 422)
        self.assertEqual(self.client(user="viewer").post(url, json={"profile": pid, "switches": ids}).status_code, 403)

    def test_a_profile_used_by_a_scan_cannot_be_deleted(self):
        admin = self.client()
        pid = admin.post("/api/snmp-profiles", json={"name": "Reader", "values": V3}).json()["id"]
        store = self.app.state.patch_poller().store
        store.arp_source_set("192.0.2.77", f"@profile:{pid}")
        self.assertEqual(admin.delete(f"/api/snmp-profiles/{pid}").status_code, 409)


    def test_saving_does_not_ask_again_after_a_passed_test(self):
        snmpown._passed.clear()
        self.addCleanup(snmpown._passed.clear)
        admin = self.client()
        self.cfg.demo = False
        url = f"/api/switches/{self.cfg.all_switches()[0].id}/snmp"
        worked = [{"step": "Read", "ok": True, "detail": ""}, {"step": "Write", "ok": True, "detail": ""}]
        with mock.patch.object(snmptest, "run", mock.AsyncMock(return_value=worked)) as ran:
            self.assertEqual(admin.post(f"{url}/test", json={"values": V3}).status_code, 200)
            self.assertEqual(ran.await_count, 1)
            with mock.patch.object(type(self.app.state.patch_poller()), "refresh", mock.AsyncMock()):
                self.assertEqual(admin.post(url, json={"values": V3}).status_code, 200)
            self.assertEqual(ran.await_count, 1)            # not tested again
        self.assertEqual(admin.get(url).json()["version"], "3")

    def test_other_settings_than_the_tested_ones_are_tested_again(self):
        snmpown._passed.clear()
        self.addCleanup(snmpown._passed.clear)
        admin = self.client()
        self.cfg.demo = False
        url = f"/api/switches/{self.cfg.all_switches()[0].id}/snmp"
        worked = [{"step": "Read", "ok": True, "detail": ""}, {"step": "Write", "ok": True, "detail": ""}]
        failed = [{"step": "Read", "ok": False, "detail": "no answer"}]
        with mock.patch.object(snmptest, "run", mock.AsyncMock(side_effect=[worked, failed])):
            admin.post(f"{url}/test", json={"values": V3})
            r = admin.post(url, json={"values": {**V3, "auth_key": "another-auth-key"}})
        self.assertEqual(r.status_code, 409)


if __name__ == "__main__":
    unittest.main()
