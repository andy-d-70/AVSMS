import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from switch_overview import auth, backup, portable, settings, winapp, winport
from switch_overview.store import Store
from switch_overview.web import create_app

PASSWORD = "file-password"


def install(folder: Path, title: str, otp: str, password_min: int):
    """A data folder with a database as the app leaves it after its first start."""
    folder.mkdir()
    config_path = winapp.write_config(folder, 8443)
    database = str(folder / "data.db")
    store = Store(database)
    store.settings_set({"mail": json.dumps({"host": "mail.example.org"}), "syslog": "x", "traps": "x", "routing": "x",
                        "syslog_receiver": "x", "kept": "yes"})
    ui = {"title": title, "auth": {"otp": otp, "password_min": password_min}, "backup": {"keep": 3}}
    store.config_set(settings.NAME, settings.seal(database, ui))
    store.close()
    cfg = settings.load(str(config_path))
    cfg.config_path = str(config_path)
    return cfg


class PortableTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.old = install(root / "old", "Old place", "required", 14)
        self.new = install(root / "new", "New", "optional", 12)

    def test_export_of_one_installation_is_imported_into_the_next(self):
        out = Path(self.tmp.name) / "out"
        name = portable.make(self.old, self.old.config_path, PASSWORD, out)
        with self.assertRaises(backup.BackupError):
            portable.take_import(self.new, str(out / name), "wrong-password")
        data = portable.data_folder(self.new)
        self.assertFalse(portable.apply_import(data), "nothing is waiting after a refused file")
        portable.take_import(self.new, str(out / name), PASSWORD)
        self.assertTrue(portable.apply_import(data))
        ui = settings.stored(self.new.database)
        self.assertEqual(ui["title"], "Old place")
        self.assertEqual(ui["auth"], {"otp": "optional", "password_min": 12}, "the login rules of this computer stay")
        self.assertNotIn("backup", ui)
        db = sqlite3.connect(self.new.database)
        self.addCleanup(db.close)
        self.assertEqual([r[0] for r in db.execute("SELECT key FROM settings ORDER BY key")], ["kept"])
        self.assertTrue(list(data.glob("before-import-*/data.db")), "what was there is kept")
        self.assertEqual(sorted(p.name for p in data.glob(".*-*")), [], "no half-done folders stay")

    def test_settings_that_would_not_load_are_refused(self):
        database = self.old.database
        store = Store(database)
        store.config_set(settings.NAME, settings.seal(database, {"sites": "not a list of sites"}))
        store.close()
        out = Path(self.tmp.name) / "out"
        name = portable.make(self.old, self.old.config_path, PASSWORD, out)
        with self.assertRaises(Exception):
            portable.take_import(self.new, str(out / name), PASSWORD)
        self.assertFalse((portable.data_folder(self.new) / portable.PENDING).exists())

    def test_signing_in_to_the_portable_app(self):
        cfg = self.new
        auth.set_htpasswd_user(str(cfg.auth["htpasswd"]), "admin", "a-long-password", rounds=4)
        with mock.patch.object(winport, "portable", True):
            with TestClient(create_app(cfg), client=("127.0.0.1", 5000), base_url="http://127.0.0.1") as client:
                r = client.post("/api/login", json={"username": "admin", "password": "a-long-password"})
                self.assertEqual(r.status_code, 200, r.text)
                me = client.get("/api/me").json()
                self.assertEqual((me["portable"], me["install"] > 0, me["setup_pending"]), (True, True, False))
                self.assertEqual(client.get("/api/portable").status_code, 200)

    def test_the_daily_backup(self):
        cfg = self.old
        folder = Path(self.tmp.name) / "copies"
        self.assertIsNone(portable.backup_if_due(cfg, cfg.config_path), "off at the start")
        (portable.data_folder(cfg) / "portable-backup.json").write_text(
            json.dumps({"folder": str(folder), "daily": True, "password": PASSWORD}), encoding="utf-8")
        name = portable.backup_if_due(cfg, cfg.config_path)
        self.assertEqual(portable.backups_in(str(folder)), [name])
        self.assertIsNone(portable.backup_if_due(cfg, cfg.config_path), "once a day")
        os.utime(folder / name, (time.time() - 2 * 86400,) * 2)
        time.sleep(1.1)                                     # the name has the second in it
        self.assertIsNotNone(portable.backup_if_due(cfg, cfg.config_path))


if __name__ == "__main__":
    unittest.main()
