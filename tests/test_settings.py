"""Settings managed in the web UI (python -m unittest -v)."""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import yaml
from fastapi.testclient import TestClient

from switch_overview import __main__ as cli
from switch_overview import auth, settings, web
from switch_overview.store import Store

PASSWORD = "p" * 20


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        htpasswd = os.path.join(self.tmp.name, "htpasswd")
        for name in ("admin", "viewer"):
            auth.set_htpasswd_user(htpasswd, name, PASSWORD, rounds=10)
        self.raw = {"database": os.path.join(self.tmp.name, "data.db"), "demo": True, "admins": ["admin"],
                    "web": {"allowed_clients": ["192.0.2.0/24"], "secure_cookies": False},
                    "auth": {"htpasswd": htpasswd, "otp": "off"},
                    "snmp_defaults": {"community": "default-secret"},
                    "sites": [{"name": "Hall", "switches": [
                        {"name": "Stage", "host": "192.0.2.11", "snmp": {"community": "stage-secret"}}]}]}
        self.path = os.path.join(self.tmp.name, "config.yaml")
        self.write()

    def write(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            yaml.safe_dump(self.raw, fh)
        os.chmod(self.path, 0o640)

    def take_over(self):
        cfg = settings.load(self.path)
        store = Store(cfg.database)
        try:
            return settings.take_over(cfg, store)
        finally:
            store.close()


class StoredTest(Base):
    def test_copied_once_and_then_the_database_counts(self):
        self.assertTrue(self.take_over())
        self.raw["poll_interval_minutes"] = 30
        self.raw["sites"] = []
        self.write()
        self.assertFalse(self.take_over())
        cfg = settings.load(self.path)
        self.assertEqual(cfg.poll_interval_s, 900)
        self.assertEqual([s.id for s in cfg.all_switches()], ["stage"])
        self.assertEqual(cfg.switch("stage").snmp.community, "stage-secret")

    def test_what_stays_in_the_file_is_read_from_it(self):
        self.take_over()
        self.raw["web"]["allowed_clients"] = ["198.51.100.0/24"]
        self.raw["admins"] = ["other"]
        self.write()
        cfg = settings.load(self.path)
        self.assertEqual(cfg.web["allowed_clients"], ["198.51.100.0/24"])
        self.assertEqual(cfg.admins, ("other",))

    def test_secrets_are_not_readable_in_the_database(self):
        self.take_over()
        for name in ("data.db", "data.db-wal"):
            path = os.path.join(self.tmp.name, name)
            if os.path.exists(path):
                with open(path, "rb") as fh:
                    self.assertNotIn(b"stage-secret", fh.read(), name)

    @mock.patch.object(cli, "_refuse_root", lambda: None)     # tests may run as root
    def test_command_line_show_import_reset(self):
        self.take_over()
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["--config", self.path, "settings", "show"]), 0)
        self.assertNotIn("stage-secret", out.getvalue())
        self.raw.update(poll_interval_minutes=30, client_search_days=3)
        self.write()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--config", self.path, "settings", "import", "poll_interval_minutes"]), 0)
        cfg = settings.load(self.path)
        self.assertEqual((cfg.poll_interval_s, cfg.client_search_days), (1800, 7))
        with redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["--config", self.path, "settings", "import", "web"]), 2)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--config", self.path, "settings", "reset"]), 0)
        self.assertEqual(settings.load(self.path).client_search_days, 3)


class ApiTest(Base):
    def setUp(self):
        super().setUp()
        self.take_over()
        self.cfg = settings.load(self.path)
        self.app = web.create_app(self.cfg)
        self.client = TestClient(self.app, client=("192.0.2.50", 5000))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.login(self.client, "admin")

    def login(self, client, name):
        reply = client.post("/api/login", json={"username": name, "password": PASSWORD})
        self.assertEqual(reply.status_code, 200)

    def values(self):
        return self.client.get("/api/settings").json()["values"]

    def change(self, section, values, **extra):
        return self.client.post(f"/api/settings/{section}", json={"values": values, **extra})

    def test_secrets_never_reach_the_browser_and_are_kept(self):
        reply = self.client.get("/api/settings")
        self.assertNotIn("secret\"", reply.text)
        self.assertNotIn("stage-secret", reply.text)
        sites = reply.json()["values"]["sites"]
        sites[0]["switches"].append({"name": "Rack", "host": "192.0.2.12"})
        self.assertEqual(self.change("sites", {"sites": sites}).status_code, 200)
        self.assertEqual(self.cfg.switch("stage").snmp.community, "stage-secret")
        self.assertEqual(self.cfg.switch("rack").snmp.community, "default-secret")
        self.assertEqual(self.change("snmp", self.values()["snmp_defaults"]).status_code, 200)
        self.assertEqual(self.cfg.switch("rack").snmp.community, "default-secret")

    def test_renaming_keeps_the_id_and_deleting_takes_the_data(self):
        sites = self.values()["sites"]
        sites[0]["name"], sites[0]["switches"][0]["name"] = "Big Hall", "Left"
        self.assertEqual(self.change("sites", {"sites": sites}).status_code, 200)
        self.assertEqual((self.cfg.site("hall").name, self.cfg.switch("stage").name), ("Big Hall", "Left"))
        self.assertEqual(self.change("sites", {"sites": []}).status_code, 200)
        self.assertEqual(self.cfg.all_switches(), [])
        self.assertEqual(self.client.get("/api/sites").json()["sites"], [])

    def test_a_change_counts_at_once_and_stays_after_a_restart(self):
        self.cfg.config_path = "/etc/example/config.yaml"
        self.assertEqual(self.change("general", {"title": "Venue"}).status_code, 200)
        self.assertEqual(self.cfg.config_path, "/etc/example/config.yaml")
        self.assertEqual(self.change("general", {"title": "Venue", "poll_interval_minutes": 5}).status_code, 200)
        self.assertEqual((self.cfg.title, self.cfg.poll_interval_s), ("Venue", 300))
        self.assertEqual(settings.load(self.path).poll_interval_s, 300)
        self.assertEqual(self.change("login", {"otp": "off", "idle_minutes": 5}).status_code, 200)
        self.assertEqual(self.client.get("/api/me").json()["idle_minutes"], 5)

    def test_wrong_values_change_nothing(self):
        for section, values in (("general", {"poll_interval_minutes": 0}), ("general", {"demo": True}),
                                ("login", {"otp": "sometimes"}), ("sites", {"sites": [{"name": "X", "switches": [{"name": "y"}]}]}),
                                ("sites", {"sites": [{"name": "X", "switches": [{"host": "192.0.2.9",
                                                                                 "snmp": {"community": "__keep__"}}]}]}),
                                ("discovery", {"networks": ["0.0.0.0/0"]})):
            with self.subTest(section=section, values=values):
                self.assertEqual(self.change(section, values).status_code, 422)
        self.assertEqual([s.id for s in self.cfg.all_switches()], ["stage"])
        self.assertEqual(self.change("web", {}).status_code, 404)

    def test_a_stored_secret_is_never_sent_to_another_server(self):
        ldap = {"url": "ldaps://dc.example.org", "bind_dn": "cn=a", "bind_password": "directory-secret",
                "user_base": "dc=example"}
        mine = {"own_password": PASSWORD}
        self.assertEqual(self.change("ldap", ldap).status_code, 200)       # no password asked (settingsweb.ASK_AGAIN is empty)
        self.assertEqual(self.change("sso", {}, own_password="wrong").status_code, 200)
        self.assertEqual(self.change("ldap", ldap, **mine).status_code, 200)
        kept = self.values()["auth"]["ldap"]
        self.assertEqual(kept["bind_password"], "__keep__")
        self.assertEqual(self.change("ldap", kept, **mine).status_code, 200)
        self.assertEqual(self.change("ldap", {**kept, "url": "ldaps://elsewhere.example.org"}, **mine).status_code, 422)
        self.assertEqual(self.change("ldap", {}, **mine).status_code, 200)

    def test_administrators_only_and_nothing_secret_in_the_journal(self):
        other = TestClient(self.app, client=("192.0.2.51", 5000))
        self.login(other, "viewer")
        self.assertEqual(other.get("/api/settings").status_code, 403)
        self.assertEqual(other.post("/api/settings/general", json={"values": {}}).status_code, 403)
        self.assertEqual(self.change("snmp", {"community": "new-secret"}).status_code, 200)
        journal = self.client.get("/api/journal").text
        self.assertIn("settings_set", journal)
        self.assertNotIn("new-secret", journal)


if __name__ == "__main__":
    unittest.main()
