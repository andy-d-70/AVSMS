"""Mail settings, password reset by mail, password rules (no network)."""
import json
import os
import re
import smtplib
import tempfile
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from switch_overview import auth, demo, mail
from switch_overview.web import create_app

from .test_web import PW, make_cfg

SMTP = {"method": "smtp", "base_url": "https://overview.example.org", "sender": "overview@example.org",
        "smtp_host": "mail.example.org", "smtp_port": 587, "smtp_security": "starttls",
        "smtp_user": "sender", "smtp_password": "mail-secret"}
GOOD = "a-new-password-of-length"


class SettingsTest(unittest.TestCase):
    def check(self, old=None, **change):
        return mail.check({**mail.FIELDS, **SMTP, **change}, old or dict(mail.FIELDS))

    def test_values(self):
        self.assertEqual(self.check()["base_url"], "https://overview.example.org")
        self.assertEqual(self.check(base_url="https://Proxy.example.org:8443/")["base_url"],
                         "https://Proxy.example.org:8443")
        for bad in ({"base_url": "http://overview.example.org"}, {"base_url": "https://x.example.org/app"},
                    {"base_url": "https://u@x.example.org"}, {"base_url": "https://x.example.org:99999"},
                    {"sender": "a@b.org\r\nBcc: c@d.org"}, {"smtp_host": "bad host"}, {"smtp_port": 0},
                    {"smtp_password": ""}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.check(**bad)
        self.assertEqual(mail.check({**mail.FIELDS, "method": "off", "client_secret": "x"}, {}), mail.FIELDS)

    def test_stored_secret_does_not_follow_to_another_server(self):
        old = self.check()
        self.assertEqual(self.check(old, smtp_password="")["smtp_password"], "mail-secret")
        for change in ({"smtp_host": "evil.example"}, {"smtp_port": 25}, {"smtp_user": "other"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(old, smtp_password="", **change)

    def test_smtp_never_without_tls(self):
        server = mock.MagicMock()
        server.__enter__.return_value = server
        server.starttls.side_effect = smtplib.SMTPNotSupportedError("no STARTTLS")
        with mock.patch("smtplib.SMTP", return_value=server), self.assertRaises(mail.MailError):
            mail.send(self.check(), "a@example.org", "s", "t")
        server.login.assert_not_called()
        server.send_message.assert_not_called()

    def test_graph(self):
        sent = []

        def post(url, data, headers):
            sent.append((url, data, headers))
            return b'{"access_token": "tkn"}' if "/token" in url else b""

        values = {**mail.FIELDS, "method": "m365", "tenant": "tid", "client_id": "app", "client_secret": "s",
                  "sender": "overview@example.org"}
        mail._graph(values, "a@example.org", "Subject", "Text", post)
        self.assertEqual(sent[0][0], "https://login.microsoftonline.com/tid/oauth2/v2.0/token")
        self.assertIn(b"grant_type=client_credentials", sent[0][1])
        self.assertEqual(sent[1][0], "https://graph.microsoft.com/v1.0/users/overview@example.org/sendMail")
        self.assertEqual(sent[1][2]["Authorization"], "Bearer tkn")
        self.assertEqual(json.loads(sent[1][1])["message"]["toRecipients"][0]["emailAddress"]["address"],
                         "a@example.org")


class ResetTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg, self.htpasswd = make_cfg(tmp.name)
        self.cfg.admins = ("alice",)
        self.mails = []
        self.app = create_app(self.cfg, poll_fn=demo.poll_switch,
                              mail_fn=lambda values, to, subject, text: self.mails.append((to, subject, text)))
        self.boss = self.browser()
        self.boss.__enter__()
        self.addCleanup(self.boss.__exit__, None, None, None)
        self.assertEqual(self.login(self.boss, "alice", PW), 200)

    def browser(self):
        return TestClient(self.app, base_url="http://testserver", client=("192.0.2.50", 1))

    def login(self, client, name, password):
        return client.post("/api/login", json={"username": name, "password": password}).status_code

    def admin_post(self, url, **body):
        return self.boss.post(url, json={**body, "own_password": PW})

    def setup_user(self, email="bob@example.org"):
        self.assertEqual(self.admin_post("/api/mail", **SMTP).status_code, 200)
        r = self.admin_post("/api/users", username="bob", password=GOOD, email=email)
        self.assertEqual(r.status_code, 200, r.text)

    def ask(self, name="bob", expect=1):
        before = len(self.mails)
        r = self.boss.post("/api/reset/request", json={"username": name})      # one lasting event loop, as in a server
        self.assertEqual((r.status_code, r.json()), (200, {"ok": True}))
        for _ in range(100 if expect else 20):                # sent in the background
            if len(self.mails) >= before + 1:
                break
            time.sleep(0.02)
        self.assertEqual(len(self.mails) - before, expect, name)
        return re.search(r"#/reset/([\w-]+)", self.mails[-1][2]).group(1) if expect else None

    def reset(self, token, password):
        return self.boss.post("/api/reset", json={"token": token, "password": password}).status_code

    def test_settings_are_for_admins_and_keep_secrets(self):
        self.assertFalse(self.boss.get("/api/login-page").json()["reset"])
        self.assertEqual(self.browser().get("/api/mail").status_code, 401)
        self.assertEqual(self.browser().post("/api/reset/request", json={"username": "bob"}).status_code, 404)
        self.assertEqual(self.boss.post("/api/mail", json=SMTP).status_code, 403)          # not confirmed
        self.setup_user()
        shown = self.boss.get("/api/mail").json()
        self.assertEqual((shown["has_smtp_password"], "smtp_password" in shown), (True, False))
        self.assertNotIn("mail-secret", self.boss.get("/api/login-page").text)
        viewer = self.browser()
        self.login(viewer, "bob", GOOD)
        self.assertEqual(viewer.get("/api/mail").status_code, 403)
        self.assertEqual(self.admin_post("/api/mail/test", to="me@example.org").status_code, 200)
        self.assertEqual(self.mails[-1][0], "me@example.org")

    def test_reset(self):
        self.setup_user()
        old_session = self.browser()
        self.assertEqual(self.login(old_session, "bob", GOOD), 200)
        token = self.ask()
        to, _subject, text = self.mails[-1]
        self.assertEqual(to, "bob@example.org")
        self.assertIn(f"https://overview.example.org/#/reset/{token}", text)
        self.assertEqual(self.reset(token, "thirteen-char"), 422)               # the link stays usable
        self.assertEqual(self.reset(token, "fourteen-chars"), 200)
        self.assertEqual(self.reset(token, "another-one-long"), 403)            # once only
        self.assertEqual(old_session.get("/api/me").status_code, 401)
        self.assertEqual(self.login(self.browser(), "bob", "fourteen-chars"), 200)

    def test_same_answer_and_no_mail_for_others(self):
        self.setup_user()
        for name in ("nobody", "alice", "../x"):                # unknown, htpasswd user, nonsense
            self.ask(name, expect=0)
        self.admin_post("/api/users", username="carol", password=GOOD)           # no address
        self.ask("carol", expect=0)

    def test_new_link_replaces_old_and_requests_are_limited(self):
        self.setup_user()
        first, second = self.ask(), self.ask()
        self.assertEqual(self.reset(first, GOOD + "x"), 403)
        self.ask()
        self.ask(expect=0)                                      # the fourth within an hour
        self.assertNotEqual(second, first)

    def test_link_ends_when_address_or_password_changes(self):
        self.setup_user()
        token = self.ask()
        self.admin_post("/api/users/local/bob", role="viewer", email="new@example.org")
        self.assertEqual(self.reset(token, GOOD + "x"), 403)
        token = self.ask()
        self.admin_post("/api/users/local/bob", role="viewer", password=GOOD + "y")
        self.assertEqual(self.reset(token, GOOD + "x"), 403)

    def test_password_rules_and_own_address(self):
        self.assertEqual(self.admin_post("/api/users", username="dan", password="only-13-chars").status_code, 422)
        self.assertEqual(self.admin_post("/api/users", username="dan", password=GOOD, email="x").status_code, 422)
        self.assertEqual(self.admin_post("/api/users", username="dan", password=GOOD, role="admin").status_code, 200)
        dan = self.browser()
        self.login(dan, "dan", GOOD)
        post = lambda **body: dan.post("/api/users/local/dan", json={**body, "own_password": GOOD}).status_code
        self.assertEqual(post(role="admin", email="dan@example.org"), 200)
        self.assertEqual(post(role="viewer", email="dan@example.org"), 422)      # not the own role
        self.assertEqual(dan.post("/api/me/password", json={"own_password": GOOD, "password": GOOD + "z"}).status_code, 200)
        self.assertEqual(dan.get("/api/me").status_code, 200)                    # this session stays

    def test_changed_htpasswd_password_ends_the_session(self):
        self.assertEqual(self.boss.get("/api/me").status_code, 200)
        time.sleep(0.01)
        auth.set_htpasswd_user(self.htpasswd, "alice", PW + "!", rounds=4)
        os.utime(self.htpasswd, (time.time() + 5, time.time() + 5))
        self.assertEqual(self.boss.get("/api/me").status_code, 401)

    def test_existing_short_password_keeps_working(self):
        with open(self.htpasswd, "a", encoding="utf-8") as f:
            import bcrypt
            f.write("old:" + bcrypt.hashpw(b"short", bcrypt.gensalt(4)).decode() + "\n")
        os.utime(self.htpasswd, (time.time() + 5, time.time() + 5))
        self.assertEqual(self.login(self.browser(), "old", "short"), 200)


if __name__ == "__main__":
    unittest.main()
