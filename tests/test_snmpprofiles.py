import asyncio
import sqlite3
import unittest
from unittest import mock

from switch_overview import config, inventory, snmp, snmpown, snmpprofiles, snmptest, store, writes

CFG = {"snmp_defaults": {"community": "test-only"}, "discovery": {"networks": ["192.0.2.0/24"]}, "sites": [{"name": "Hall", "switches": [
    {"name": "sw-1", "host": "192.0.2.1"}, {"name": "sw-2", "host": "192.0.2.2", "snmp": {"version": "3", "user": "reader",
     "auth_protocol": "SHA512", "auth_key": "test-auth-key", "priv_protocol": "AES", "priv_key": "test-priv-key"}}]}]}
V3 = {"version": "3", "user": "reader", "auth_protocol": "SHA512", "auth_key": "test-auth-key", "priv_protocol": "AES", "priv_key": "test-priv-key"}


class ProfileTest(unittest.TestCase):
    def test_limits_of_a_profile(self):
        base = config.SnmpCreds()
        snmpprofiles.check(snmpown.creds_of(base, V3))
        for bad in ({**V3, "priv_protocol": "AES256"}, {**V3, "priv_protocol": "DES"}, {**V3, "auth_key": "x" * 33},
                    {**V3, "user": "u" * 31}):
            with self.assertRaises(config.ConfigError):
                snmpprofiles.check(snmpown.creds_of(base, bad))
        snmpprofiles.check(snmpown.creds_of(base, {**V3, "priv_protocol": "none", "priv_key": ""}))   # authNoPriv

    def test_in_use_follows_the_settings(self):
        cfg = config.parse(CFG)
        mine = [{"id": 5, "name": "Reader", "snmp": V3}, {"id": 6, "name": "Unused", "snmp": {**V3, "user": "other"}}]
        found = snmpprofiles.usage(cfg, {}, mine)
        self.assertEqual([s["name"] for s in found[0]], ["sw-1"])
        self.assertEqual([s["name"] for s in found[5]], ["sw-2"])
        self.assertNotIn(6, found)

    def test_stored_sealed_unique_and_deleted(self):
        db = store.Store(":memory:")
        pid = db.snmp_profile_save(None, "Reader", V3)
        self.assertEqual(db.snmp_profiles_all(), [{"id": pid, "name": "Reader", "snmp": V3}])
        raw = db._db.execute("SELECT value FROM snmp_profiles").fetchone()[0]
        self.assertNotIn("test-auth-key", raw)
        with self.assertRaises(sqlite3.IntegrityError):
            db.snmp_profile_save(None, "reader", V3)            # names are unique, any case
        db.snmp_profile_save(pid, "Renamed", V3)
        self.assertEqual(db.snmp_profiles_all()[0]["name"], "Renamed")
        db.snmp_profile_delete(pid)
        self.assertEqual(db.snmp_profiles_all(), [])


class TestRunTest(unittest.TestCase):
    def run_steps(self, read=None, write=None):
        sw = config.parse(CFG).switch("sw-1")
        with mock.patch.object(snmptest, "_read", mock.AsyncMock(side_effect=read, return_value=(None, b"Rack 1"))), \
                mock.patch.object(snmptest, "_write_same", mock.AsyncMock(side_effect=write)):
            return asyncio.run(snmptest.run(sw, snmpown.creds_of(sw.snmp, V3)))

    def test_ok_when_read_and_write_work(self):
        self.assertEqual([(s["step"], s["ok"]) for s in self.run_steps()], [("Read", True), ("Write", True)])

    def test_a_failed_read_stops_before_the_write(self):
        steps = self.run_steps(read=ConnectionError("Wrong SNMP PDU digest"))
        self.assertEqual([(s["step"], s["ok"]) for s in steps], [("Read", False)])
        self.assertIn("authentication failed", steps[0]["detail"])

    def test_write_refused_is_said_in_plain_words(self):
        steps = self.run_steps(write=PermissionError("noAccess"))
        self.assertEqual([(s["step"], s["ok"]) for s in steps], [("Read", True), ("Write", False)])
        self.assertEqual(steps[1]["detail"], "no write access with these settings")
        for s in steps:
            self.assertNotIn("test-auth-key", s["detail"])


class WriteCredentialsTest(unittest.TestCase):
    def test_a_v3_switch_writes_with_its_own_user_else_the_write_user(self):
        cfg = config.parse(CFG)
        v2, v3 = cfg.switch("sw-1"), cfg.switch("sw-2")
        self.assertIsNone(writes.own_credentials(v2))                    # v2c: no write access of its own
        own = writes.own_credentials(v3)
        self.assertEqual((own["user"], own["auth"], own["priv"]), ("reader", "SHA512", "AES"))
        system = {"user": "w", "auth": "SHA", "priv": "AES", "sealed": "", "switches": {}}
        self.assertIsNone(writes.credentials_for(":memory:", system, v2))        # no write user either
        self.assertEqual(writes.credentials_for(":memory:", system, v3)["user"], "reader")

    def test_authentication_without_encryption_does_not_write(self):
        sw = config.parse(CFG).switch("sw-2")
        weak = config.SnmpCreds(version="3", user="r", auth_protocol="SHA", auth_key="test-auth-key")
        from dataclasses import replace
        self.assertIsNone(writes.own_credentials(replace(sw, snmp=weak)))


class ProfileAsTemplateTest(unittest.TestCase):
    def test_a_profile_works_as_the_settings_of_a_scan(self):
        cfg = config.parse(CFG)
        snmpprofiles.load(cfg, [{"id": 5, "name": "Reader", "snmp": V3}])
        template = inventory.template(cfg, f"{inventory.PROFILE}5")
        self.assertEqual((template.id, template.snmp.user), ("@profile:5", "reader"))
        self.assertIsNone(inventory.template(cfg, f"{inventory.PROFILE}6"))        # gone
        self.assertIsNone(inventory.template(cfg, f"{inventory.PROFILE}x"))


if __name__ == "__main__":
    unittest.main()
