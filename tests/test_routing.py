import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from starlette.testclient import TestClient

from switch_overview import auth, backup, config, routing, store, web

PASSWORD = "correct-horse-battery"
ORIGIN = {"origin": "http://testserver"}


class Base(unittest.TestCase):
    AUTH = {}
    NO_DNS = True           # the webhook host is not looked up (no network in the tests)

    def setUp(self):
        if self.NO_DNS:
            patcher = mock.patch("switch_overview.netaccess.ensure_public")
            patcher.start()
            self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        ht = self.tmp / "htpasswd"
        for name in ("boss", "deputy", "audio"):
            auth.set_htpasswd_user(ht, name, PASSWORD, rounds=10)
        self.cfg = config.parse({
            "web": {"allowed_clients": ["192.0.2.0/24"], "secure_cookies": False},
            "database": str(self.tmp / "o.db"),
            "auth": {"htpasswd": str(ht), "otp": "off", **self.AUTH},
            "admins": ["boss", "deputy"],
            "sites": [{"name": "Hall", "switches": [{"name": "one", "host": "192.0.2.11"}]},
                      {"name": "Yard", "switches": [{"name": "two", "host": "192.0.2.12"}]}],
        })

        async def poll(sw):
            return {"ports": []}

        self.app = web.create_app(self.cfg, poll_fn=poll)
        self.admin = self.login("boss", enter=True)
        self.store = store.Store(self.cfg.database)

    def login(self, name, enter=False, password=PASSWORD):
        client = TestClient(self.app, headers=ORIGIN, client=("192.0.2.50", 1))
        if enter:                                # the app starts once; the others only sign in
            client.__enter__()
            self.addCleanup(client.__exit__, None, None, None)
        self.assertEqual(client.post("/api/login", json={"username": name, "password": password}).status_code, 200)
        return client

    def post(self, who, path, body=None, code=200):
        r = who.post(path, json=body or {})
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def grid(self, rows, teams_url="", code=200):
        return self.post(self.admin, "/api/routing", {"rows": rows, "teams_url": teams_url, "own_password": PASSWORD}, code)


class RoutingTest(Base):
    def ask(self, who):
        self.post(who, "/api/intercom/requests", {"topic": "other", "text": "please"})

    def inbox(self, who):
        return who.get("/api/health").json()["inbox"]

    def test_nobody_ticked_means_every_administrator(self):
        audio, deputy = self.login("audio"), self.login("deputy")
        self.ask(audio)
        self.assertEqual((self.inbox(self.admin), self.inbox(deputy)), (1, 1))

    def test_a_tick_narrows_who_is_alerted_but_not_who_sees(self):
        audio, deputy = self.login("audio"), self.login("deputy")
        self.grid([{"key": "htpasswd:deputy", "cols": ["requests"]}])
        self.ask(audio)
        self.assertEqual((self.inbox(self.admin), self.inbox(deputy)), (0, 1))
        self.assertEqual(len(self.admin.get("/api/intercom").json()["items"]), 1)

    def test_warnings_follow_the_site_column_and_the_rest(self):
        deputy = self.login("deputy")
        self.grid([{"key": "htpasswd:boss", "cols": ["site:hall"]}, {"key": "htpasswd:deputy", "cols": ["rest"]}])
        for switch in ("one", "two"):
            self.store.save_ok(switch, time.time(), {"ports": []})
            self.store.save_error(switch, time.time(), "timeout")
        seen = {who: sorted(m["switch_name"] for m in client.get("/api/intercom").json()["items"])
                for who, client in (("boss", self.admin), ("deputy", deputy))}
        self.assertEqual(seen, {"boss": ["one"], "deputy": ["two"]})

    def test_mail_and_teams_get_what_is_new_once(self):
        audio = self.login("audio")
        self.post(self.admin, "/api/mail", {"method": "smtp", "base_url": "https://av-switch.example.org", "sender": "a@example.org",
                                            "smtp_host": "mail.example.org", "own_password": PASSWORD})
        url = "https://flows.example.org/hook?sig=secret"
        shown = self.grid([{"key": "htpasswd:boss", "cols": ["requests"], "mail": True, "address": "boss@example.org"},
                           {"key": "teams", "cols": ["site:hall"]}], url)
        self.assertNotIn("sig=", json.dumps(shown) + json.dumps(self.store.settings_get()))
        sender = routing.Sender({"store": self.store, "auth": auth.Authenticator(auth.parse(self.cfg.auth), self.store)},
                                self.cfg, web.listed)
        sender.batches()
        self.ask(audio)
        self.store.save_ok("one", time.time(), {"ports": []})
        self.store.save_error("one", time.time(), "timeout")
        sent = {kind: (target, subject, text) for kind, target, subject, text in sender.batches()}
        target, subject, text = sent["mail"]
        self.assertEqual(target, "boss@example.org")
        self.assertRegex(subject, r"^\[AV Switch\] Request #\d+: Something else, audio$")
        self.assertIn("> please", text)
        self.assertIn("AV Switch Management System", text.html)
        self.assertEqual(sent["teams"][::2], (url, ["one (Hall) stopped answering"]))
        self.assertEqual(sender.batches(), [])

    def test_each_user_chooses_what_is_mailed(self):
        audio = self.login("audio")
        self.post(self.admin, "/api/mail", {"method": "smtp", "base_url": "https://av-switch.example.org", "sender": "a@example.org",
                                            "smtp_host": "mail.example.org", "own_password": PASSWORD})
        self.grid([{"key": "htpasswd:boss", "cols": [], "mail": True, "address": "boss@example.org"}])
        self.assertFalse(audio.get("/api/intercom").json()["can_mail"])              # no address
        mine = self.admin.get("/api/intercom").json()
        self.assertEqual((mine["can_mail"], mine["mail"]), (True, []))
        sender = self.app.state.alerts()
        sender.batches()
        chosen = self.post(self.admin, "/api/intercom/prefs", {"mail": ["announce", "offline"]})
        self.assertEqual(chosen["mail"], ["announce", "offline"])
        self.store.save_ok("one", time.time(), {"ports": []})
        self.store.save_error("one", time.time(), "timeout")
        self.store.message_add({"kind": "announce", "source": "htpasswd", "username": "deputy", "to_kind": "all",
                                "text": "<b>tonight</b> https://evil.example.org"})
        (kind, target, subject, text), = sender.batches()
        self.assertEqual((kind, target, subject), ("mail", "boss@example.org", "[AV Switch] 2 new messages"))
        self.assertIn("&lt;b&gt;tonight&lt;/b&gt;", text.html)                        # as written, never markup or a link
        self.assertNotIn('href="https://evil', text.html)

    def test_an_answer_goes_to_both_as_a_thread(self):
        audio = self.login("audio")
        self.post(self.admin, "/api/mail", {"method": "smtp", "base_url": "https://av-switch.example.org", "sender": "a@example.org",
                                            "smtp_host": "mail.example.org", "own_password": PASSWORD})
        self.grid([{"key": "htpasswd:boss", "cols": ["requests"], "mail": True, "address": "boss@example.org"}])
        self.store.user_put("local", "carl", "viewer", "x")
        self.store.user_email("carl", "carl@example.org")
        sender = self.app.state.alerts()
        sender.batches()
        self.store.message_add({"kind": "request", "source": "local", "username": "carl", "to_kind": "admins",
                                "topic": "other", "text": "please", "status": "open"})
        asked = {t: (s, x.thread) for _, t, s, x in sender.batches()}
        self.assertEqual(sorted(asked), ["boss@example.org", "carl@example.org"])
        number = self.admin.get("/api/intercom").json()["items"][0]["id"]
        self.post(self.admin, f"/api/intercom/{number}/answer", {"action": "deny", "answer": "not now"})
        answered = sender.batches()
        self.assertEqual({t: (s, x.thread) for _, t, s, x in answered}, asked)          # same subject, same thread
        self.assertIn("> please", answered[0][3])
        self.assertIn("    > not now", answered[0][3])
        self.assertEqual(sender.batches(), [])

    def test_only_administrators_and_https(self):
        self.grid([{"key": "htpasswd:audio", "cols": ["requests"]}], code=422)
        self.grid([], "http://flows.example.org/hook", code=422)
        self.grid([{"key": "htpasswd:boss", "cols": [], "mail": True}], code=422)
        self.post(self.login("audio"), "/api/routing", {"rows": []}, 403)


class ReportTest(Base):
    def test_reports_reach_the_administrators_who_filter_them(self):
        audio = self.login("audio")
        self.post(audio, "/api/intercom/reports", {"topic": "bug", "title": "Map is empty", "text": "after login", "page": "map"})
        item = self.admin.get("/api/intercom").json()["items"][0]
        self.assertEqual((item["kind"], item["meta"]["title"], item["status"]), ("report", "Map is empty", "open"))
        number = item["id"]
        self.post(self.admin, f"/api/intercom/{number}/approve", {}, 422)
        self.post(self.admin, f"/api/intercom/{number}/answer", {"action": "sent", "link": "https://evil.example.org/"}, 422)
        link = "https://github.com/andy-d-70/av-switch-management/issues/7"
        self.post(self.admin, f"/api/intercom/{number}/answer", {"action": "sent", "link": link})
        mine = audio.get("/api/intercom").json()["items"][0]
        self.assertEqual((mine["status"], mine["done"]), ("sent", link))


class PolicyTest(Base):
    AUTH = {"password_min": 12, "password_days": 30}

    def test_length_and_expiry(self):
        self.post(self.admin, "/api/users", {"username": "carol", "password": "elevenchars", "own_password": PASSWORD}, 422)
        self.post(self.admin, "/api/users", {"username": "carol", "password": "twelve-chars", "own_password": PASSWORD})
        carol = self.login("carol", password="twelve-chars")
        self.assertFalse(carol.get("/api/me").json()["password_expired"])
        self.store.settings_set({"pw_at:carol": str(int(time.time()) - 31 * 86400)})
        self.assertTrue(carol.get("/api/me").json()["password_expired"])
        self.assertEqual(carol.get("/api/sites").status_code, 403)
        self.post(carol, "/api/me/password", {"password": "another-twelve", "own_password": "twelve-chars"})
        self.assertEqual(carol.get("/api/sites").status_code, 200)


class SetupTest(Base):
    def test_shows_once_on_a_new_installation_only(self):
        self.assertTrue(self.admin.get("/api/me").json()["setup_pending"])
        checks = {c["name"]: c["state"] for c in self.admin.get("/api/setup").json()["checks"] if c["name"] in ("backup", "mail")}
        self.assertEqual(checks, {"backup": "warn", "mail": "info"})
        self.post(self.admin, "/api/setup/done")
        self.assertFalse(self.admin.get("/api/me").json()["setup_pending"])
        self.assertEqual(self.login("audio").get("/api/setup").status_code, 403)


class SealTest(unittest.TestCase):
    def test_mail_password_is_not_in_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "o.db")
            db = store.Store(path)
            old = json.dumps({"method": "smtp", "smtp_password": "plain-old-password"})
            db._db.execute("INSERT INTO settings (key, value) VALUES ('mail', ?)", (old,))     # an earlier version
            db.seal_secrets()

            def raw():
                return b"".join(f.read_bytes() for f in Path(tmp).glob("o.db*"))

            self.assertNotIn(b"plain-old-password", raw())
            self.assertEqual(db.settings_get()["mail"], old)
            db.settings_set({"mail": json.dumps({"client_secret": "brand-new-secret"})})
            self.assertNotIn(b"brand-new-secret", raw())
            self.assertIn("brand-new-secret", db.settings_get()["mail"])
            db.close()


class ScheduleTest(unittest.TestCase):
    def test_due(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config.parse({"database": str(Path(tmp) / "o.db"), "auth": {"htpasswd": str(Path(tmp) / "h")},
                                "sites": []})
            wanted = backup.parse({"schedule": "*-*-* 02:00:00", "destinations": [{"type": "local", "path": "/srv/x"}]})
            self.assertFalse(backup.due(cfg, backup.parse({})))
            self.assertTrue(backup.due(cfg, wanted))                     # never made one
            noon = time.mktime((2026, 3, 10, 12, 0, 0, 0, 0, -1))
            backup.failed(cfg, "x")
            Path(backup.status_path(cfg)).write_text(json.dumps({"at": noon, "ok": True}))
            self.assertFalse(backup.due(cfg, wanted, noon + 3600))
            self.assertTrue(backup.due(cfg, wanted, noon + 15 * 3600))


if __name__ == "__main__":
    unittest.main()
