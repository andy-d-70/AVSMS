"""One-time passwords (TOTP): codes, the grace countdown, set-up at login and from a session, backup codes, reset."""
import base64
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock
import types

from fastapi.testclient import TestClient

from switch_overview import __main__ as cli, auth, demo, otp
from switch_overview.store import Store
from switch_overview.web import create_app

from .test_web import PW, grant, make_cfg


class CodeTest(unittest.TestCase):
    def test_rfc6238_vector(self):
        secret = base64.b32encode(b"12345678901234567890").decode()
        self.assertEqual(otp.verify(secret, "287082", 0, now=59), 1)          # RFC 6238, T = 59 s (last six digits)
        self.assertIsNone(otp.verify(secret, "287082", 1, now=59))            # the same step does not count twice
        self.assertIsNone(otp.verify(secret, "287083", 0, now=59))
        self.assertIsNone(otp.verify(secret, "287082", 0, now=59 + 3 * otp.STEP_S))   # too old

    def test_neighbour_steps_and_spacing(self):
        s = otp.new_secret()
        code = otp.code_now(s, now=1000)
        self.assertIsNotNone(otp.verify(s, f"{code[:3]} {code[3:]}", 0, now=1000 + otp.STEP_S))
        self.assertEqual(len(otp.backup_codes()), otp.BACKUP_COUNT)
        vault = otp.Vault(None)
        self.assertEqual(vault.mac("ABCDE-fghjk"), vault.mac("abcdefghjk"))
        self.assertNotEqual(vault.mac("abcdefghjk"), otp.Vault(None).mac("abcdefghjk"))     # keyed per install

    def test_vault_keeps_its_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "otp.key")
            token = otp.Vault(path).encrypt("SECRET")
            self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
            self.assertEqual(otp.Vault(path).decrypt(token), "SECRET")
            self.assertIsNone(otp.Vault(None).decrypt(token))                   # another key


class WebOtpTest(unittest.TestCase):
    def setUp(self, **extra):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg, _ = make_cfg(self.tmp.name, otp_grace_logins=2, **extra)
        self.cfg.admins = ("alice",)
        auth.set_htpasswd_user(self.cfg.auth["htpasswd"], "bob", PW, rounds=4)
        grant(self.cfg, "bob")
        self.app = create_app(self.cfg, poll_fn=demo.poll_switch)
        # Started once, like a server: a second start of the same app takes over its background tasks,
        # and stopping the first then fails on Python 3.11 ("Event loop is closed").
        started = TestClient(self.app, base_url="http://testserver", client=("192.0.2.50", 1))
        started.__enter__()
        self.addCleanup(started.__exit__, None, None, None)

    def client(self):
        return TestClient(self.app, base_url="http://testserver", client=("192.0.2.50", 1))

    def login(self, c, user="bob"):
        return c.post("/api/login", json={"username": user, "password": PW})

    def enroll_at_login(self, c, user="bob"):
        r = self.login(c, user).json()
        self.assertEqual(r["otp"], "enroll")
        self.assertTrue(r["qr"].startswith("data:image/svg+xml"))
        done = c.post("/api/login/otp", json={"ticket": r["ticket"], "code": otp.code_now(r["secret"])})
        self.assertEqual(done.status_code, 200, done.text)
        return r["secret"], done.json()["backup"]

    def test_countdown_then_set_up_then_code(self):
        now = time.time()                  # one 30 s step for the whole test: a code must not renew half way
        clock = mock.patch.object(otp, "time", types.SimpleNamespace(time=lambda: now))
        clock.start()
        self.addCleanup(clock.stop)
        c = self.client()
        lefts = [self.login(c).json()["otp"]["left"] for _ in range(2)]
        self.assertEqual(lefts, [1, 0])                                           # 2 logins without, counting down
        self.assertEqual(c.get("/api/me").json()["otp"], {"mode": "required", "enrolled": False, "left": 0})
        c.post("/api/logout")
        secret, backup = self.enroll_at_login(c)                                  # the third must set it up
        self.assertEqual(len(backup), otp.BACKUP_COUNT)
        self.assertEqual(c.get("/api/me").status_code, 200)
        c.post("/api/logout")
        step = self.login(c).json()
        self.assertEqual((step["otp"], c.get("/api/me").status_code), ("code", 401))   # no session before the code
        self.assertEqual(c.post("/api/login/otp", json={"ticket": step["ticket"], "code": "000000"}).status_code, 403)
        # the code used at the set-up is refused (same step), a backup code works once
        self.assertEqual(c.post("/api/login/otp", json={"ticket": step["ticket"], "code": otp.code_now(secret)}).status_code, 403)
        self.assertEqual(c.post("/api/login/otp", json={"ticket": step["ticket"], "code": backup[0]}).status_code, 200)
        c.post("/api/logout")
        again = self.login(c).json()["ticket"]
        self.assertEqual(c.post("/api/login/otp", json={"ticket": again, "code": backup[0]}).status_code, 403)
        self.assertEqual(len(Store(self.cfg.database).otp_get("htpasswd", "bob")["backup"]), otp.BACKUP_COUNT - 1)

    def test_ticket_ends_after_five_wrong_codes(self):
        c = self.client()
        for _ in range(2):
            self.login(c)
        r = self.login(c).json()
        codes = [c.post("/api/login/otp", json={"ticket": r["ticket"], "code": "123456"}).status_code for _ in range(6)]
        self.assertEqual(codes[:5], [403] * 5)
        self.assertIn(codes[5], (410, 429))
        self.assertEqual(c.post("/api/login/otp", json={"ticket": "made-up", "code": "123456"}).status_code, 410)

    def test_ticket_belongs_to_the_client(self):
        c = self.client()
        for _ in range(2):
            self.login(c)
        r = self.login(c).json()
        other = TestClient(self.app, base_url="http://testserver", client=("192.0.2.51", 1))
        self.assertEqual(other.post("/api/login/otp", json={"ticket": r["ticket"], "code": otp.code_now(r["secret"])}).status_code, 410)

    def test_set_up_from_a_session_and_admin_reset(self):
        bob = self.client()
        self.login(bob)
        self.assertEqual(bob.post("/api/me/otp/setup", json={"own_password": "wrong-password"}).status_code, 403)
        setup = bob.post("/api/me/otp/setup", json={"own_password": PW}).json()
        self.assertEqual(bob.post("/api/me/otp/confirm", json={"ticket": setup["ticket"], "code": "000000"}).status_code, 403)
        ok = bob.post("/api/me/otp/confirm", json={"ticket": setup["ticket"], "code": otp.code_now(setup["secret"])})
        self.assertEqual(len(ok.json()["backup"]), otp.BACKUP_COUNT)
        self.assertEqual(bob.post("/api/me/otp/disable", json={"own_password": PW}).status_code, 422)   # required here
        new = bob.post("/api/me/otp/backup", json={"own_password": PW}).json()["backup"]
        self.assertNotEqual(new, ok.json()["backup"])
        root = self.client()
        for _ in range(2):                                      # alice still has logins left
            self.assertTrue(self.login(root, "alice").json()["ok"])
        users = {u["username"]: u["otp"] for u in root.get("/api/users").json()["users"]}
        self.assertEqual(users, {"alice": "0 left", "bob": "on"})
        self.assertEqual(root.post("/api/users/htpasswd/alice/otp-reset", json={"own_password": PW}).status_code, 422)   # not oneself
        self.assertEqual(root.post("/api/users/htpasswd/bob/otp-reset", json={"own_password": PW}).status_code, 200)
        self.assertEqual(bob.get("/api/me").status_code, 401)                     # sessions ended
        self.assertEqual(self.login(bob).json()["otp"], "enroll")                # sets it up again at once

    def test_secret_is_stored_encrypted(self):
        c = self.client()
        for _ in range(2):
            self.login(c)
        secret, _ = self.enroll_at_login(c)
        stored = sqlite3.connect(self.cfg.database).execute("SELECT secret FROM user_otp WHERE username='bob'").fetchone()[0]
        self.assertNotIn(secret, stored)
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "otp.key")))

    def test_cli_reset(self):
        c = self.client()
        for _ in range(2):
            self.login(c)
        self.enroll_at_login(c)
        args = type("A", (), {"username": "bob", "source": "htpasswd"})
        self.assertEqual(cli.cmd_otp_reset(self.cfg, args), 0)
        self.assertEqual(Store(self.cfg.database).otp_get("htpasswd", "bob")["grace"], 0)
        args.username = "nobody"
        self.assertEqual(cli.cmd_otp_reset(self.cfg, args), 1)


class OptionalAndOffTest(WebOtpTest):
    def setUp(self):
        super().setUp(otp="optional")

    def test_countdown_then_set_up_then_code(self):
        c = self.client()
        for _ in range(4):                                      # no countdown when optional
            self.assertEqual(self.login(c).json()["otp"], {"mode": "optional", "enrolled": False})
        setup = c.post("/api/me/otp/setup", json={"own_password": PW}).json()
        c.post("/api/me/otp/confirm", json={"ticket": setup["ticket"], "code": otp.code_now(setup["secret"])})
        self.assertEqual(c.post("/api/me/otp/disable", json={"own_password": PW}).status_code, 200)
        c.post("/api/logout")
        self.assertTrue(self.login(c).json()["ok"])

    test_ticket_ends_after_five_wrong_codes = test_set_up_from_a_session_and_admin_reset = None
    test_secret_is_stored_encrypted = test_cli_reset = test_ticket_belongs_to_the_client = None


class ExemptTest(WebOtpTest):
    def test_exempt_suppresses_banner_and_grace(self):
        c = self.client()
        admin_c = self.client()
        # admin exempts bob
        admin_c.post("/api/login", json={"username": "alice", "password": PW})
        r = admin_c.post("/api/users/htpasswd/bob/otp-exempt",
                         json={"own_password": PW, "exempt": True})
        self.assertEqual(r.status_code, 200)
        # bob logs in directly (no otp step)
        r = self.login(c).json()
        self.assertTrue(r.get("ok"), r)
        # /api/me/otp must not include "left" (which triggers the banner)
        otp_status = c.get("/api/me/otp").json()
        self.assertNotIn("left", otp_status)
        self.assertTrue(otp_status.get("exempt"))
        self.assertFalse(otp_status.get("enrolled"))

    test_ticket_ends_after_five_wrong_codes = test_set_up_from_a_session_and_admin_reset = None
    test_secret_is_stored_encrypted = test_cli_reset = test_ticket_belongs_to_the_client = None


class OffTest(unittest.TestCase):
    def test_off_and_config_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _ = make_cfg(tmp, otp="off")
            grant(cfg, "alice")
            app = create_app(cfg, poll_fn=demo.poll_switch)
            with TestClient(app, base_url="http://testserver", client=("192.0.2.50", 1)) as c:
                for _ in range(8):
                    self.assertTrue(c.post("/api/login", json={"username": "alice", "password": PW}).json()["ok"])
                self.assertEqual(c.get("/api/me").json()["otp"], {"mode": "off", "enrolled": False})
        for bad in ({"otp": "maybe"}, {"otp_grace_logins": -1}, {"otp_grace_logins": True}, {"otp_issuer": "a:b"}):
            with self.subTest(bad=bad), self.assertRaises(Exception):
                auth.parse({"htpasswd": "/x", **bad})
        self.assertEqual(auth.parse({"htpasswd": "/x"}).otp, "required")


if __name__ == "__main__":
    unittest.main()
