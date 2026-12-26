"""Auth + web API tests (no network): python -m unittest -v"""
import os
import tempfile
import time
import unittest

from fastapi.testclient import TestClient
from ldap3 import MOCK_SYNC, Connection, Server

from switch_overview import auth, config, demo
from switch_overview.store import Store
from switch_overview.web import create_app

PW = "correct-horse-battery"


def make_cfg(tmp, **auth_extra):
    htp = os.path.join(tmp, "htpasswd")
    auth.set_htpasswd_user(htp, "alice", PW, rounds=4)
    return config.parse({
        "demo": True, "database": os.path.join(tmp, "t.db"),
        "web": {"secure_cookies": False, "allowed_clients": ["192.0.2.0/24"],
                "trusted_proxies": ["198.51.100.1"]},
        "auth": {"htpasswd": htp, **auth_extra},
        "sites": [{"name": "Site A", "switches": [
            {"name": "SW 1", "host": "192.0.2.1", "model": "M4250-10G2F-PoE+"},
            {"name": "SW 2", "host": "192.0.2.99"}]}],
    }), htp


def grant(cfg, username, sites=("site-a",), source="htpasswd"):
    """Selects the sites a viewer may see."""
    store = Store(cfg.database)
    store.sites_set(source, username, list(sites))
    store.close()


class WebTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg, self.htp = make_cfg(self.tmp.name)
        self.app = create_app(self.cfg, poll_fn=demo.poll_switch)
        self.client = TestClient(self.app, base_url="http://testserver", client=("192.0.2.50", 50000))
        self.client.__enter__()
        grant(self.cfg, "alice")

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.tmp.cleanup()

    def login(self, user="alice", pw=PW):
        return self.client.post("/api/login", json={"username": user, "password": pw})

    def test_a_saved_old_subtitle_counts_as_the_default(self):
        import sqlite3
        db = sqlite3.connect(self.cfg.database)
        db.execute("INSERT OR REPLACE INTO settings VALUES ('login_subtitle', 'Read-only VLAN and port overview')")
        db.commit()
        db.close()
        self.assertEqual(self.client.get("/api/login-page").json()["subtitle"], "AV Switch Management System")

    def test_requires_login(self):
        for path in ("/api/me", "/api/sites", "/api/switches/sw-1"):
            self.assertEqual(self.client.get(path).status_code, 401, path)
        # the UI shell itself is public (contains no data)
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_idle_logout(self):
        self.login()
        import sqlite3
        age = lambda seconds: (db := sqlite3.connect(self.cfg.database), db.execute(
            "UPDATE sessions SET last_seen = last_seen - ?", (seconds,)), db.commit(), db.close())
        seen = lambda: sqlite3.connect(self.cfg.database).execute("SELECT last_seen FROM sessions").fetchone()[0]
        self.assertEqual(self.client.get("/api/me").json()["idle_minutes"], 30)
        age(20 * 60)
        before = seen()
        self.assertEqual(self.client.get("/api/session").status_code, 200)      # looking ...
        self.assertEqual(seen(), before)                                        # ... is no activity
        self.assertEqual(self.client.post("/api/session", headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.client.post("/api/session").status_code, 200)
        self.assertGreater(seen(), before + 1000)
        age(31 * 60)
        for path in ("/api/session", "/api/me"):
            self.assertEqual(self.client.get(path).status_code, 401, path)

    def test_idle_exempt_and_config(self):
        cfg = auth.parse({"htpasswd": "/x", "idle_exempt": ["display"], "idle_minutes": 5})
        limit = lambda c, name: auth.Authenticator(c, None).idle_limit({"source": "htpasswd", "username": name})
        self.assertEqual((limit(cfg, "display"), limit(cfg, "Display"), limit(cfg, "bob")), (0, 300, 300))
        self.assertEqual(limit(auth.parse({"htpasswd": "/x", "idle_minutes": 0}), "bob"), 0)
        for bad in ({"idle_minutes": -1}, {"idle_minutes": 5000}, {"idle_exempt": "display"}):
            with self.assertRaises(config.ConfigError):
                auth.parse({"htpasswd": "/x", **bad})

    def test_login_flow_and_data(self):
        self.assertEqual(self.login(pw="wrong").status_code, 401)
        r = self.login()
        self.assertEqual(r.status_code, 200)
        self.assertIn("httponly", r.headers["set-cookie"].lower())
        self.assertIn("samesite=strict", r.headers["set-cookie"].lower())
        self.assertEqual(self.client.get("/api/me").json()["user"], "alice")
        sw = self.client.get("/api/switches/sw-1").json()
        self.assertEqual(sw["site"]["name"], "Site A")
        self.assertTrue(sw["data"]["ports"])
        self.assertEqual(self.client.get("/api/switches/nope").status_code, 404)
        sites = self.client.get("/api/sites").json()
        self.assertEqual(sites["sites"][0]["switches"][0]["summary"]["model"], "M4250-10G2F-PoE+")
        self.assertNotIn("community", str(sites) + str(sw))
        self.client.post("/api/logout")
        self.assertEqual(self.client.get("/api/me").status_code, 401)

    def test_security_headers(self):
        r = self.client.get("/api/me")
        self.assertIn("frame-ancestors 'none'", r.headers["content-security-policy"])
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(self.client.get("/openapi.json").status_code, 200)  # SPA fallback, not schema
        self.assertNotIn("openapi", self.client.get("/openapi.json").text[:200])

    def test_cross_origin_login_refused(self):
        r = self.client.post("/api/login", json={"username": "alice", "password": PW},
                             headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)

    def test_rate_limit(self):
        for _ in range(5):
            self.login(pw="wrong")
        self.assertEqual(self.login().status_code, 429)   # even correct pw is blocked now

    def test_user_removed_ends_session(self):
        self.login()
        self.assertEqual(self.client.get("/api/me").status_code, 200)
        with open(self.htp, "w") as fh:
            fh.write("")
        os.utime(self.htp, (time.time() + 5, time.time() + 5))  # ensure new mtime
        self.assertEqual(self.client.get("/api/me").status_code, 401)

    def test_bad_input(self):
        self.assertEqual(self.login(user="a" * 65).status_code, 422)
        self.assertEqual(self.login(user="bad user").status_code, 401)
        r = self.client.post("/api/login", json={"username": "a", "password": "b", "x": 1})
        self.assertEqual(r.status_code, 422)


    def test_allowlist(self):
        def get(peer, xff=None):
            c = TestClient(self.app, client=(peer, 1234))
            return c.get("/", headers={"X-Forwarded-For": xff} if xff else {}).status_code
        self.assertEqual(get("192.0.2.77"), 200)                     # allowed network
        self.assertEqual(get("203.0.113.9"), 403)                    # not allowed
        self.assertEqual(get("203.0.113.9", "192.0.2.5"), 403)       # untrusted peer: XFF ignored
        self.assertEqual(get("198.51.100.1", "192.0.2.5"), 200)      # trusted proxy, allowed client
        self.assertEqual(get("198.51.100.1", "203.0.113.9"), 403)    # trusted proxy, foreign client
        self.assertEqual(get("198.51.100.1", "192.0.2.5, 203.0.113.9"), 403)  # spoofed left entry
        self.assertEqual(get("198.51.100.1"), 403)                   # proxy itself not allowed
        self.assertEqual(get("198.51.100.1", "garbage"), 403)

    def test_rate_limit_uses_forwarded_ip(self):
        proxy = TestClient(self.app, client=("198.51.100.1", 1234))
        for _ in range(5):
            proxy.post("/api/login", json={"username": "x", "password": "wrong"},
                       headers={"X-Forwarded-For": "192.0.2.66"})
        other = proxy.post("/api/login", json={"username": "alice", "password": PW},
                           headers={"X-Forwarded-For": "192.0.2.67"})
        self.assertEqual(other.status_code, 200)   # other user behind same proxy not blocked


class HtpasswdTest(unittest.TestCase):
    def test_only_bcrypt(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h")
            auth.set_htpasswd_user(path, "bob", PW, rounds=4)
            with open(path, "a") as fh:
                fh.write("md5user:$apr1$abc$def\n# comment\n")
            self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o640")
            h = auth.Htpasswd(path)
            self.assertTrue(h.verify("bob", PW))
            self.assertFalse(h.verify("bob", "nope"))
            self.assertFalse(h.verify("md5user", "x"))
            self.assertFalse(h.verify("nobody", PW))


class LdapTest(unittest.TestCase):
    def setUp(self):
        self.server = Server("mock")
        conn = Connection(self.server, client_strategy=MOCK_SYNC)
        conn.strategy.add_entry("cn=svc,dc=example,dc=org", {"userPassword": "svcpw", "objectClass": "person"})
        conn.strategy.add_entry("cn=carol,ou=users,dc=example,dc=org",
                                {"userPassword": PW, "sAMAccountName": "carol", "objectClass": "user"})

    def ldap(self, **cfg):
        lc = auth.parse_ldap({"url": "ldaps://ldap.example.org", **cfg})
        return auth.LdapAuth(lc, server_factory=lambda: self.server,
                             connection_factory=lambda s, **kw: Connection(s, client_strategy=MOCK_SYNC, **kw))

    def test_search_bind(self):
        la = self.ldap(bind_dn="cn=svc,dc=example,dc=org", bind_password="svcpw",
                       user_base="ou=users,dc=example,dc=org")
        self.assertTrue(la.verify("carol", PW))
        self.assertFalse(la.verify("carol", "wrong"))
        self.assertFalse(la.verify("carol", ""))          # no unauthenticated bind
        self.assertFalse(la.verify("*", PW))              # filter injection escaped

    def test_direct_bind(self):
        la = self.ldap(user_template="cn={username},ou=users,dc=example,dc=org")
        self.assertTrue(la.verify("carol", PW))
        self.assertFalse(la.verify("carol", "x"))

    def test_config_validation(self):
        for bad in ({"url": "ldap://x"},                       # plain ldap without start_tls
                    {"url": "ldaps://x"},                      # no user lookup configured
                    {"url": "ldaps://x", "user_template": "{username}@x", "foo": 1}):
            with self.subTest(bad=bad), self.assertRaises(config.ConfigError):
                auth.parse_ldap(bad)


if __name__ == "__main__":
    unittest.main()
