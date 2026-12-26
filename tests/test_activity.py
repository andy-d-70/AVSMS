"""Activity journal, syslog export and acknowledging warnings (python -m unittest -v)."""
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from switch_overview import auth, config, demo, journal, status, syslogout, winport
from switch_overview.store import SERVER_ACKS, Store
from switch_overview.web import create_app

PW = "correct-horse-battery"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        htp = os.path.join(self.tmp.name, "htpasswd")
        for name in ("alice", "viewer"):
            auth.set_htpasswd_user(htp, name, PW, rounds=4)
        self.cfg = config.parse({
            "database": os.path.join(self.tmp.name, "t.db"),
            "web": {"allowed_clients": ["192.0.2.0/24"], "tls": {"mode": "off"}},
            "auth": {"htpasswd": htp, "otp": "off"}, "admins": ["alice"], "snmp_defaults": {"community": "test-only"},
            "sites": [{"name": "Hall", "switches": [{"name": "sw-1", "host": "192.0.2.1"},
                                                    {"name": "sw-2", "host": "192.0.2.2"}]}]})
        self.app = create_app(self.cfg, poll_fn=demo.poll_switch)
        self.outer = TestClient(self.app, base_url="https://localhost", client=("192.0.2.50", 1000))
        self.outer.__enter__()

    def tearDown(self):
        self.outer.__exit__(None, None, None)
        self.tmp.cleanup()

    def client(self, user="alice"):
        c = TestClient(self.app, base_url="https://localhost", client=("192.0.2.50", 1000))
        c.cookies.clear()
        r = c.post("/api/login", json={"username": user, "password": PW})
        self.assertEqual(r.status_code, 200)
        return c

    def rows(self, **filters):
        store = Store(self.cfg.database)
        try:
            return store.journal_get(1000, **filters)
        finally:
            store.close()


class JournalTest(Base):
    def test_every_writing_route_is_classified(self):
        with mock.patch.object(winport, "portable", True):      # its routes too; a server does not have them
            app = create_app(self.cfg, poll_fn=demo.poll_switch)
        writing = {(m, r.path) for r in app.routes for m in (getattr(r, "methods", None) or ())
                   if m in ("POST", "PUT", "DELETE")}
        known = set(journal.ACTIONS) | journal.OWN | journal.NOT_A_CHANGE
        self.assertEqual(writing - known, set())
        self.assertEqual(known - writing, set())

    def test_sign_in_out_failures_and_changes(self):
        c = self.client()
        c.post("/api/login", json={"username": "mallory", "password": "x" * 20})
        self.assertEqual(c.post("/api/switches/sw-1/enabled", json={"enabled": False}).status_code, 200)
        self.assertEqual(c.post("/api/switches/nope/enabled", json={"enabled": False}).status_code, 404)
        self.assertEqual(c.post("/api/logout").status_code, 200)
        found = {r["action"]: r for r in self.rows()}
        self.assertEqual(set(found), {"login", "login_failed", "switch_disable", "logout"})
        self.assertEqual((found["login_failed"]["admin"], found["login_failed"]["detail"]),
                         ("mallory", "from 192.0.2.50: wrong user name or password"))
        self.assertEqual((found["switch_disable"]["admin"], found["switch_disable"]["target"],
                          found["switch_disable"]["detail"]), ("alice", "sw-1", "from 192.0.2.50: enabled=False"))
        self.assertNotIn(PW, repr(self.rows()))

    def test_secrets_of_a_body_are_not_written(self):
        self.assertEqual(journal.describe({"password": "p", "own_password": "o", "community": "c", "name": "n"}), "name=n")

    def test_hammering_does_not_fill_the_journal(self):
        store = Store(self.cfg.database)
        try:
            failed = journal.FailedLogins(store)
            for _ in range(50):
                failed.add("bob", "192.0.2.9", "wrong user name or password")
            self.assertEqual(len(store.journal_get(1000)), 1)
            for n in range(500):
                failed.add(f"u{n}", "192.0.2.9", "wrong user name or password")
            self.assertLessEqual(len(store.journal_get(1000)), journal.FAILED_PER_MINUTE + 1)
        finally:
            store.close()

    def test_filter_and_retention(self):
        c = self.client()
        self.client("viewer")
        d = c.get("/api/journal?who=VIEW").json()
        self.assertEqual([r["admin"] for r in d["rows"]], ["viewer"])
        self.assertEqual(d["days"], journal.KEEP_DAYS)
        store = Store(self.cfg.database)
        try:
            store._db.execute("UPDATE admin_journal SET ts = ? WHERE admin = 'viewer'", (time.time() - 40 * 86400,))
            self.assertEqual(c.post("/api/journal/retention", json={"days": 30}).status_code, 200)
            self.assertNotIn("viewer", [r["admin"] for r in store.journal_get(100)])
        finally:
            store.close()
        self.assertEqual(self.client("viewer").get("/api/journal").status_code, 403)


class SyslogTest(Base):
    def udp(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        s.settimeout(10)
        self.addCleanup(s.close)
        return s

    def test_message_is_one_clean_line(self):
        m = syslogout.message(0, syslogout.WARNING, "journal", "a\nb\x00c")
        self.assertTrue(m.startswith(b"<132>1 1970-01-01T00:00:00.000Z "))
        self.assertTrue(m.endswith(b"journal - a b c"))

    def test_journal_and_warnings_are_sent_from_the_switch_on(self):
        server = self.udp()
        c = self.client()
        body = {"host": "127.0.0.1", "port": server.getsockname()[1], "proto": "udp", "own_password": PW}
        self.assertEqual(c.post("/api/security/syslog/test", json=body).json(), {"ok": True, "confirmed": False})
        self.assertIn(b"test message", server.recv(4096))
        self.assertEqual(c.post("/api/security/syslog", json=body).status_code, 200)
        c.post("/api/login", json={"username": "mallory", "password": "x" * 20})
        got, end = b"", time.time() + 10
        while time.time() < end and not (b"login_failed user=mallory" in got and b" app - " in got):
            got += server.recv(4096) + b"\n"
        self.assertIn(b"login_failed user=mallory source=- from 192.0.2.50", got)
        self.assertIn(b" app - ", got)
        self.assertNotIn(b"journal - login user=alice", got)          # from before the switch-on
        self.assertEqual(c.get("/api/security").json()["syslog"]["host"], "127.0.0.1")
        self.assertEqual(c.post("/api/security/syslog", json=dict(body, host="")).status_code, 200)
        self.assertNotIn("host", c.get("/api/security").json()["syslog"])

    def test_tcp_framing_and_nothing_is_lost_while_the_server_is_away(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        self.addCleanup(listener.close)
        store = Store(os.path.join(self.tmp.name, "q.db"))
        self.addCleanup(store.close)
        forwarder = syslogout.Forwarder(store)
        forwarder.configure({"host": "127.0.0.1", "port": port, "proto": "tcp"})
        store.journal_add("local", "bob", "login")
        with self.assertRaises(OSError), self.assertLogs("switch_overview.syslog", "WARNING"):
            forwarder.flush_once()                                  # bound, not listening: refused
        listener.listen()
        got = []

        def take():
            conn, _ = listener.accept()
            with conn:
                while chunk := conn.recv(4096):
                    got.append(chunk)

        thread = threading.Thread(target=take)
        thread.start()
        forwarder.flush_once()
        thread.join(10)
        length, _, rest = b"".join(got).partition(b" ")
        self.assertEqual(int(length), len(rest))
        self.assertIn(b"login user=bob", rest)
        self.assertIsNone(forwarder.state["error"])

    def test_bad_input(self):
        c = self.client()
        for body in ({"host": "udp://x"}, {"host": "a b"}, {"host": "x", "port": 0}, {"host": "x", "proto": "http"}):
            self.assertEqual(c.post("/api/security/syslog", json=dict(body, own_password=PW)).status_code, 422, body)
        self.assertEqual(self.client("viewer").post("/api/security/syslog", json={"host": ""}).status_code, 403)


class AckAllTest(Base):
    def full_disk(self):
        return mock.patch.object(status, "host", return_value=dict(status.demo_host(), disk=4.0))

    def test_acknowledge_all(self):
        c = self.client()
        c.get("/api/switches/sw-1")
        store = Store(self.cfg.database)
        self.addCleanup(store.close)
        store.save_error("sw-2", time.time(), "no answer")
        with self.full_disk():
            before = c.get("/api/health").json()
            self.assertEqual((before["offline"], len(before["warnings"])), (1, 1))
            viewer = self.client("viewer")
            self.assertEqual(viewer.post("/api/health/ack-all").json()["acknowledged"], 0)
            self.assertEqual(c.get("/api/health").json()["offline"], 1)
            self.assertGreaterEqual(c.post("/api/health/ack-all").json()["acknowledged"], 2)
            after = c.get("/api/health").json()
            self.assertEqual((after["offline"], after["hardware"], after["warnings"]), (0, 0, []))
            self.assertEqual([w["by"] for w in after["server"]], ["alice"])
            self.assertEqual(c.post("/api/health/server", json={"key": "disk", "ack": False}).status_code, 200)
            self.assertEqual(len(c.get("/api/health").json()["warnings"]), 1)
            c.post("/api/health/ack-all")
            store.prune({"sw-1", "sw-2"})                             # a restart keeps it
            self.assertEqual(c.get("/api/health").json()["warnings"], [])
        c.get("/api/health")                                          # gone: forgotten
        self.assertNotIn(SERVER_ACKS, store.acks_all())
        with self.full_disk():
            self.assertEqual(len(c.get("/api/health").json()["warnings"]), 1)

    def test_viewers_do_not_touch_server_warnings(self):
        v = self.client("viewer")
        self.assertEqual(v.get("/api/health").json()["server"], [])
        self.assertEqual(v.post("/api/health/server", json={"key": "disk"}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
