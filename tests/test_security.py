"""Security page and the login network gate (python -m unittest -v)."""
import argparse
import asyncio
import contextlib
import io
import json
import os
import dataclasses
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from switch_overview import __main__ as cli
from switch_overview import auth, backup, config, demo, otp, sso
from switch_overview.store import Store
from switch_overview.web import create_app

PW = "correct-horse-battery"
HOME, AWAY = "192.0.2.50", "192.0.2.77"


def run(coro):
    return asyncio.run(coro)


class GateTest(unittest.TestCase):
    """The Authenticator alone: where a user may log in from."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.htp = os.path.join(self.tmp.name, "htpasswd")
        for name in ("alice", "boss", "dbadmin"):
            auth.set_htpasswd_user(self.htp, name, PW, rounds=4)
        self.store = Store(os.path.join(self.tmp.name, "t.db"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def make(self, **extra):
        cfg = auth.parse({"htpasswd": self.htp, "otp": "off", **extra})
        return auth.Authenticator(cfg, self.store, admins=frozenset({"boss"}))

    def journal(self, action):
        return [r for r in self.store.journal_get(50) if r["action"] == action]

    def test_user_rule(self):
        a = self.make()
        self.store.user_ips_set("htpasswd", "alice", ["192.0.2.50/32"])
        self.assertIsInstance(run(a.login("alice", PW, HOME)), str)
        self.assertIsNone(run(a.login("alice", PW, AWAY)))
        self.assertEqual(a.limiter.count(f"ip:{AWAY}"), 1)              # counts as a failed login
        self.assertIn("outside the user's allowed networks", self.journal("ip_refused")[0]["detail"])
        self.assertIsInstance(run(a.login("boss", PW, AWAY)), str)     # other users: no rule

    def test_same_name_other_source_has_its_own_rule(self):
        self.store.user_ips_set("ldap", "alice", ["198.51.100.0/24"])
        self.assertIsInstance(run(self.make().login("alice", PW, AWAY)), str)

    def test_admin_networks_before_the_one_time_password(self):
        """Regression: the admin check used to come after the OTP step, so a code bypassed it."""
        a = self.make(otp="required", admin_allowed_ips=["192.0.2.50/32"])
        secret = otp.new_secret()
        self.store.otp_enable("htpasswd", "boss", a.vault.encrypt(secret), [], 0)
        self.assertEqual(run(a.login("boss", PW, HOME))["otp"], "code")
        self.assertIsNone(run(a.login("boss", PW, AWAY)))               # no ticket at all

    def test_role_admins_are_covered_too(self):
        a = self.make(admin_allowed_ips=["192.0.2.50/32"])
        self.store.user_put("htpasswd", "dbadmin", "admin")
        self.assertIsNone(run(a.login("dbadmin", PW, AWAY)))
        self.assertIsInstance(run(a.login("alice", PW, AWAY)), str)     # a viewer is not

    def test_rule_added_while_the_code_is_typed(self):
        a = self.make(otp="required")
        secret = otp.new_secret()
        self.store.otp_enable("htpasswd", "alice", a.vault.encrypt(secret), [], 0)
        ticket = run(a.login("alice", PW, AWAY))["ticket"]
        self.store.user_ips_set("htpasswd", "alice", ["192.0.2.50/32"])
        self.assertIsNone(run(a.login_code(ticket, otp.code_now(secret), AWAY)))

    def test_sso_refused(self):
        a = self.make()
        self.store.user_ips_set("oidc", "carol@example.org", ["192.0.2.50/32"])
        identity = {"username": "carol@example.org", "subject": "s1", "groups": [], "confirmed": False}
        with self.assertRaises(sso.Denied):
            run(a.sso_login(identity, AWAY))
        self.assertIsInstance(run(a.sso_login(identity, HOME)), str)

    def test_sessions_of_folds_like_the_rules(self):
        self.store.session_create("h1", "ÄRZTE", "ldap", 0, 9e9, [], 0, "", HOME)
        self.store.session_create("h2", "Bob", "htpasswd", 0, 9e9, [], 0, "", HOME)
        self.assertEqual(self.store.sessions_of("ldap", auth.name_key("ldap", "Ärzte")), [("h1", HOME)])
        self.assertEqual(self.store.sessions_of("htpasswd", "bob"), [])          # local names keep their case

    def test_limiter_lists_locks(self):
        lim = auth.RateLimiter(max_failures=2, window_s=60)
        lim.fail("ip:x", now=100)
        self.assertEqual(lim.locked(now=101), [])
        lim.fail("ip:x", now=110)
        self.assertEqual(lim.locked(now=111), [("ip:x", 2, 160)])
        self.assertEqual(lim.locked(now=161), [])

    def test_default_community(self):
        from switch_overview import config
        self.assertTrue(config.SnmpCreds().default_community)
        self.assertTrue(config.SnmpCreds(community="Private").default_community)
        self.assertFalse(config.SnmpCreds(community="s3cret-av").default_community)
        self.assertFalse(config.SnmpCreds(version="3", user="u").default_community)
        with self.assertLogs("switch_overview.config", "WARNING") as logs:
            config.parse({"auth": {"htpasswd": "/x"}, "sites": [{"name": "A", "switches": [
                {"name": f"S{n}", "host": f"192.0.2.{n}"} for n in range(1, 4)]}]})
        self.assertEqual(len([m for m in logs.output if "factory SNMP community" in m]), 1)  # once, not per switch

    def test_damaged_rule_refuses(self):
        a = self.make()
        self.store.user_ips_set("htpasswd", "alice", ["not-a-network"])
        self.assertIsNone(run(a.login("alice", PW, HOME)))

    def test_lockout_settings_survive_a_restart(self):
        a = self.make()
        a.set_lockout(3, 10)
        self.store.settings_set({"lockout_failures": "3", "lockout_minutes": "10"})
        b = self.make()
        self.assertEqual((b.cfg.lockout_failures, b.limiter.max_failures, b.limiter.window_s), (3, 3, 600))
        self.assertEqual(b.config_lockout, (5, 5))
        for _ in range(3):
            run(b.login("alice", "wrong", AWAY))
        with self.assertRaises(PermissionError):
            run(b.login("alice", PW, AWAY))


class SecurityPageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        htp = os.path.join(self.tmp.name, "htpasswd")
        for name in ("alice", "viewer"):
            auth.set_htpasswd_user(htp, name, PW, rounds=4)
        self.cfg = config.parse({
            "demo": True, "database": os.path.join(self.tmp.name, "t.db"), "admins": ["alice"],
            "web": {"secure_cookies": False, "allowed_clients": ["192.0.2.0/24"]},
            "auth": {"htpasswd": htp, "otp": "off"},
            "sites": [{"name": "Site A", "switches": [{"name": "SW 1", "host": "192.0.2.1"}]}]})
        self.app = create_app(self.cfg, poll_fn=demo.poll_switch)
        self.base = TestClient(self.app, base_url="http://testserver", client=(HOME, 49999))
        self.base.__enter__()                  # one lifespan; the other clients share its state

    def tearDown(self):
        self.base.__exit__(None, None, None)
        self.tmp.cleanup()

    def bare(self, ip):
        return TestClient(self.app, base_url="http://testserver", client=(ip, 50000))

    def client(self, ip=HOME, user="alice"):
        c = self.bare(ip)
        self.assertEqual(c.post("/api/login", json={"username": user, "password": PW}).status_code, 200)
        return c

    def post(self, c, path, **body):
        return c.post(path, json={"own_password": PW, **body})

    def test_admins_only(self):
        self.assertEqual(self.client(user="viewer").get("/api/security").status_code, 403)
        d = self.client().get("/api/security").json()
        self.assertEqual(d["your_ip"], HOME)
        self.assertEqual(d["allowed_clients"], ["192.0.2.0/24"])
        self.assertEqual([s["me"] for s in d["sessions"] if s["username"] == "alice"], [True])
        self.assertNotIn("_hash", d["sessions"][0])
        self.assertTrue(all(s["ip"] for s in d["sessions"]))

    def test_backup_now(self):
        admin = self.client()
        self.assertEqual(self.client(user="viewer").post("/api/backup/now", json={}).status_code, 403)
        r = admin.post("/api/backup/now", json={})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "no backup destination is set up"))
        word, target = os.path.join(self.tmp.name, "pw"), os.path.join(self.tmp.name, "out")
        with open(word, "w") as fh:
            fh.write("a long backup password 1")
        os.chmod(word, 0o600)
        written = os.path.join(self.tmp.name, "config.yaml")
        with open(written, "w") as fh:
            fh.write("demo: true\n")
        self.cfg.backup = {"password_file": word, "destinations": [{"type": "local", "path": target}]}
        self.cfg.config_path = written
        asked = admin.post("/api/backup/now", json={}).json()["asked"]
        for _ in range(300):
            state = admin.get("/api/backup/now").json()
            if not state["pending"] and state["last"]:
                break
            time.sleep(0.1)
        self.assertTrue(state["last"]["ok"], state)
        self.assertGreaterEqual(state["last"]["at"], asked - 1)
        self.assertEqual(os.listdir(target), [state["last"]["file"]])
        self.assertTrue(state["folder"].endswith("backups"))

    def test_download_and_upload_of_backups(self):
        word, target = os.path.join(self.tmp.name, "pw"), os.path.join(self.tmp.name, "out")
        with open(word, "w") as fh:
            fh.write("a long backup password 1")
        os.chmod(word, 0o600)
        written = os.path.join(self.tmp.name, "config.yaml")
        with open(written, "w") as fh:
            fh.write("demo: true\n")
        self.cfg.backup = {"password_file": word, "destinations": [{"type": "local", "path": target}]}
        made = backup.run(self.cfg, written, backup.parse(self.cfg.backup), log2n=14)["file"]
        admin, viewer = self.client(), self.client(user="viewer")
        self.assertEqual(viewer.get("/api/backup/files").status_code, 403)
        self.assertIn(made, [f["name"] for f in admin.get("/api/backup/files").json()["files"]])
        self.assertNotIn(target, admin.get("/api/backup/files").text)

        self.assertEqual(admin.post(f"/api/backup/files/{made}", json={"own_password": "wrong"}).status_code, 403)
        for name in ("..%2Fpw", "pw", "backup-20000101-000000.tar.gz.enc"):
            self.assertEqual(self.post(admin, f"/api/backup/files/{name}").status_code, 404, name)
        got = self.post(admin, f"/api/backup/files/{made}")
        with open(os.path.join(target, made), "rb") as fh:
            data = fh.read()
        self.assertEqual((got.status_code, got.content), (200, data))

        def send(c, body, own=PW, theirs=""):
            words = json.dumps({"own_password": own, "backup_password": theirs}).encode() + b"\n"
            return c.post(f"/api/backup/upload?name={made}", content=words + body,
                          headers={"Content-Type": "application/octet-stream"})

        self.assertEqual(admin.post("/api/backup/upload", content=b"no line of passwords").status_code, 422)

        self.assertEqual(send(viewer, data).status_code, 403)
        self.assertEqual(send(admin, data, own="wrong").status_code, 403)
        self.assertEqual(send(admin, data, theirs="another long password").status_code, 409)
        self.assertEqual(send(admin, b"not a backup" * 10).status_code, 409)
        folder = backup.upload_folder(self.cfg)
        self.assertEqual(os.listdir(folder), [])                     # nothing refused is kept
        reply = send(admin, data + b"")
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(os.listdir(folder), [made])
        self.assertTrue(reply.json()["command"].endswith(f"install.sh --restore {os.path.join(folder, made)}"))
        rows = sqlite3.connect(self.cfg.database).execute("SELECT action FROM admin_journal").fetchall()
        self.assertIn(("backup_download",), rows)
        self.assertIn(("backup_upload",), rows)

        waiting = admin.get("/api/backup/files").json()["uploaded"]
        self.assertEqual(waiting, [{"name": made, "command": reply.json()["command"]}])
        self.assertEqual(viewer.delete("/api/backup/upload").status_code, 403)
        self.assertEqual(admin.delete("/api/backup/upload").status_code, 200)
        self.assertEqual(os.listdir(folder), [])
        self.assertTrue(os.path.exists(os.path.join(target, made)))          # only the uploaded copy
        self.assertEqual(admin.delete("/api/backup/upload").status_code, 404)
        self.assertEqual(admin.get("/api/backup/files").json()["uploaded"], [])
        rows = sqlite3.connect(self.cfg.database).execute("SELECT action FROM admin_journal").fetchall()
        self.assertIn(("backup_upload_delete",), rows)

    def test_backups_are_deleted_only_on_this_server(self):
        nowhere = os.path.join(self.tmp.name, "none")     # never the real folders of an installation on this machine
        for name in ("PRE_UPGRADE_DIR", "DEFAULT_FOLDER"):
            patch = mock.patch.object(backup, name, nowhere)
            patch.start()
            self.addCleanup(patch.stop)
        here, share = os.path.join(self.tmp.name, "out"), os.path.join(self.tmp.name, "share")
        names = [f"backup-202601{day:02d}-000000.tar.gz.enc" for day in (1, 2, 3)]
        for folder, kept in ((here, names), (share, names[:1])):
            os.makedirs(folder)
            for name in kept:
                with open(os.path.join(folder, name), "w") as fh:
                    fh.write("x")
        self.cfg.backup = {"destinations": [{"type": "local", "path": here}, {"type": "nfs", "path": share}]}
        admin, viewer = self.client(), self.client(user="viewer")
        self.assertEqual(viewer.delete(f"/api/backup/files/{names[1]}").status_code, 403)
        self.assertEqual(viewer.post("/api/backup/delete-all", json={"own_password": PW}).status_code, 403)
        for name in ("pw", "..%2Fpw", "backup-20000101-000000.tar.gz.enc"):
            self.assertEqual(admin.delete(f"/api/backup/files/{name}").status_code, 404, name)
        self.assertEqual(admin.delete(f"/api/backup/files/{names[1]}").json(), {"names": [names[1]]})
        self.assertEqual(sorted(os.listdir(here)), [names[0], names[2]])
        self.assertEqual(admin.post("/api/backup/delete-all", json={"own_password": "wrong"}).status_code, 403)
        self.assertEqual(self.post(admin, "/api/backup/delete-all").json(), {"names": [names[0]]})
        self.assertEqual(os.listdir(here), [names[2]])                  # the newest stays
        self.assertEqual(os.listdir(share), [names[0]])                 # a share is never touched
        listed = {f["name"]: f["deletable"] for f in admin.get("/api/backup/files").json()["files"]}
        self.assertEqual(listed, {names[2]: True, names[0]: False})
        self.assertEqual(self.post(admin, "/api/backup/delete-all").status_code, 409)
        with open(os.path.join(share, "backup-20260104-000000.tar.gz.enc"), "w") as fh:
            fh.write("x")
        self.assertEqual(self.post(admin, "/api/backup/delete-all").status_code, 409)
        self.assertEqual(os.listdir(here), [names[2]])
        rows = sqlite3.connect(self.cfg.database).execute("SELECT action FROM admin_journal").fetchall()
        self.assertIn(("backup_delete",), rows)
        self.assertIn(("backup_delete_all",), rows)

    def test_a_delete_request_starts_no_backup(self):
        backup.request_delete(self.cfg, ["backup-20260101-000000.tar.gz.enc"])
        self.assertFalse(backup.take_request(self.cfg))
        self.assertEqual(backup.take_deletes(self.cfg), ["backup-20260101-000000.tar.gz.enc"])
        self.assertEqual(backup.take_deletes(self.cfg), [])
        for first, second in ((backup.request, None), (None, backup.request)):     # either order: "Backup now" stays
            if first:
                first(self.cfg)
            backup.request_delete(self.cfg, ["backup-20260101-000000.tar.gz.enc"])
            if second:
                second(self.cfg)
            self.assertTrue(backup.take_request(self.cfg))
            backup.take_deletes(self.cfg)

    def test_under_systemd_the_backup_unit_deletes(self):
        here = os.path.join(self.tmp.name, "out")
        os.makedirs(here)
        name = "backup-20260101-000000.tar.gz.enc"
        with open(os.path.join(here, name), "w") as fh:
            fh.write("x")
        self.cfg.backup = {"destinations": [{"type": "local", "path": here}]}
        unit = os.path.join(self.tmp.name, "unit.path")
        open(unit, "w").close()
        nowhere = os.path.join(self.tmp.name, "none")
        with mock.patch.object(backup, "PATH_UNIT", unit), mock.patch.dict(os.environ, {"INVOCATION_ID": "x"}), \
                mock.patch.object(backup, "PRE_UPGRADE_DIR", nowhere), mock.patch.object(backup, "DEFAULT_FOLDER", nowhere):
            self.assertEqual(self.client().delete(f"/api/backup/files/{name}").status_code, 200)
            self.assertEqual(os.listdir(here), [name])                  # the app itself removes nothing
            args = argparse.Namespace(action="run", if_due=True, config="unused", pre_upgrade_dir=None)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.cmd_backup(self.cfg, args), 0)     # what the unit runs
            self.assertEqual(os.listdir(here), [])
            self.assertFalse(os.path.exists(backup.request_path(self.cfg)))

    def test_rule_ends_sessions_from_elsewhere(self):
        admin, away = self.client(), self.client(AWAY, "viewer")
        r = self.post(admin, "/api/security/ip-rules/htpasswd/viewer", cidrs=["192.0.2.50", "192.0.2.50/32"])
        self.assertEqual(r.json(), {"ok": True, "cidrs": ["192.0.2.50/32"], "ended": 1})
        self.assertEqual(away.get("/api/me").status_code, 401)
        login = away.post("/api/login", json={"username": "viewer", "password": PW})
        self.assertEqual(login.status_code, 401)                  # same answer as a wrong password
        self.assertEqual(self.client(HOME, "viewer").get("/api/me").status_code, 200)
        rows = sqlite3.connect(self.cfg.database).execute("SELECT action FROM admin_journal").fetchall()
        self.assertIn(("ip_rule_set",), rows)
        self.assertIn(("ip_refused",), rows)
        self.assertEqual(self.post(admin, "/api/security/ip-rules/htpasswd/viewer", cidrs=[]).json()["cidrs"], [])
        self.assertEqual(self.client(AWAY, "viewer").get("/api/me").status_code, 200)

    def test_own_rule_asks_first(self):
        admin = self.client()
        r = self.post(admin, "/api/security/ip-rules/htpasswd/alice", cidrs=["198.51.100.0/24"])
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.json()["detail"].startswith("SELF: "))
        self.assertEqual(admin.get("/api/me").status_code, 200)              # nothing changed
        r = self.post(admin, "/api/security/ip-rules/htpasswd/alice", cidrs=["198.51.100.0/24"], confirm_self=True)
        self.assertEqual(r.json()["ended"], 1)
        self.assertEqual(admin.get("/api/me").status_code, 401)
        ok = self.post(self.client(AWAY, "viewer"), "/api/security/ip-rules/htpasswd/alice", cidrs=["192.0.2.50/32"])
        self.assertEqual(ok.status_code, 403)                                 # a viewer may not

    def test_rule_input_checked(self):
        admin = self.client()
        for cidrs, code in ((["nonsense"], 422), ([f"192.0.2.{n}" for n in range(51)], 422)):
            self.assertEqual(self.post(admin, "/api/security/ip-rules/htpasswd/viewer", cidrs=cidrs).status_code, code)
        self.assertEqual(self.post(admin, "/api/security/ip-rules/htpasswd/nobody", cidrs=["192.0.2.1"]).status_code, 404)
        self.assertEqual(self.post(admin, "/api/security/ip-rules/ldap/newcomer", cidrs=["192.0.2.1"]).status_code, 200)
        self.assertEqual(self.post(admin, "/api/security/ip-rules/ldap/bad%20name", cidrs=["192.0.2.1"]).status_code, 404)
        self.assertEqual(admin.post("/api/security/ip-rules/htpasswd/viewer", json={"own_password": PW, "cidrs": [],
                                                                                    "extra": 1}).status_code, 422)
        self.assertEqual(admin.post("/api/security/ip-rules/htpasswd/viewer", json={"own_password": PW, "cidrs": []},
                                    headers={"Origin": "https://evil.example"}).status_code, 403)

    def test_lockout(self):
        admin = self.client()
        r = self.post(admin, "/api/security/lockout", failures=3, minutes=20)
        self.assertEqual(r.json(), {"ok": True, "failures": 3, "minutes": 20})
        self.assertEqual(admin.get("/api/security").json()["lockout"]["changed"], True)
        self.assertEqual(self.post(admin, "/api/security/lockout", failures=3).status_code, 422)
        bad = self.bare(HOME)
        for _ in range(2):
            bad.post("/api/login", json={"username": "nobody", "password": "x" * 14})
        r = self.post(admin, "/api/security/lockout", failures=2, minutes=20)      # 2 failures from my address
        self.assertEqual(r.status_code, 409)
        self.assertIn("locked out", r.json()["detail"])
        self.assertEqual(self.post(admin, "/api/security/lockout", failures=2, minutes=20, confirm_self=True).status_code, 200)
        r = self.post(admin, "/api/security/lockout", failures=None, minutes=None)
        self.assertEqual(r.json()["failures"], 5)
        self.assertNotIn("lockout_failures", Store(self.cfg.database).settings_get())

    def test_end_session(self):
        admin, other = self.client(), self.client(AWAY, "viewer")
        sessions = admin.get("/api/security").json()["sessions"]
        mine = next(s for s in sessions if s["me"])
        theirs = next(s for s in sessions if s["username"] == "viewer")
        self.assertEqual(self.post(admin, f"/api/security/sessions/{mine['id']}/end").status_code, 422)
        self.assertEqual(self.post(admin, f"/api/security/sessions/{theirs['id']}/end").status_code, 200)
        self.assertEqual(other.get("/api/me").status_code, 401)
        self.assertEqual(self.post(admin, f"/api/security/sessions/{theirs['id']}/end").status_code, 404)

    def test_failed_logins_listed_and_unlocked(self):
        admin = self.client()
        bad = self.bare(AWAY)
        for _ in range(5):
            bad.post("/api/login", json={"username": "viewer", "password": "x" * 14})
        self.assertEqual(bad.post("/api/login", json={"username": "viewer", "password": PW}).status_code, 429)
        d = admin.get("/api/security").json()
        self.assertEqual(d["failures"][0]["reason"], "locked out")
        self.assertEqual(d["failures"][-1], {**d["failures"][-1], "username": "viewer", "ip": AWAY,
                                              "reason": "wrong user name or password"})
        keys = {l["key"] for l in d["locked"]}
        self.assertEqual(keys, {f"ip:{AWAY}", "user:viewer"})
        self.assertEqual(self.post(admin, "/api/security/unlock", key="ip:192.0.2.1").status_code, 404)
        for key in keys:
            self.assertEqual(self.post(admin, "/api/security/unlock", key=key).status_code, 200)
        self.assertEqual(bad.post("/api/login", json={"username": "viewer", "password": PW}).status_code, 200)
        rows = sqlite3.connect(self.cfg.database).execute("SELECT target FROM admin_journal WHERE action='unlock'").fetchall()
        self.assertEqual(sorted(r[0] for r in rows), sorted(keys))
        self.assertEqual(self.post(self.client(HOME, "viewer"), "/api/security/unlock", key="user:x").status_code, 403)

    def test_factory_community_warned(self):
        admin = self.client()
        self.assertFalse([w for w in admin.get("/api/status").json()["warnings"] if "community" in w])   # demo: no SNMP
        self.cfg.demo = False
        data = admin.get("/api/status").json()       # about switches: on the Network page, not under the server
        self.assertIn("1 switch uses the factory SNMP community (public/private): SW 1", data["switch_warnings"])
        self.assertFalse([w for w in data["warnings"] if "community" in w])

    def test_factory_community_stays_acknowledged(self):
        admin = self.client()
        self.cfg.demo = False
        def warning():
            return next(w for w in admin.get("/api/health").json()["server"] if w["key"].startswith("community:"))
        first = self.cfg.all_switches()[0]
        second = dataclasses.replace(first, id="sw-new", name="SW new")
        self.cfg.sites[0].switches.append(second)
        self.cfg._by_id[second.id] = second
        self.assertIsNone(warning()["by"])
        self.cfg.disabled[first.id] = 0.0                     # one less: another list, another key
        self.assertEqual(admin.post("/api/health/server", json={"key": warning()["key"]}).status_code, 200)
        self.assertEqual(warning()["by"], "alice")
        del self.cfg.disabled[first.id]                       # one that was never acknowledged
        self.assertIsNone(warning()["by"])
        self.assertEqual(admin.post("/api/health/server", json={"key": warning()["key"]}).status_code, 200)
        self.cfg.disabled[second.id] = 0.0                    # fewer than acknowledged: stays quiet
        self.assertEqual(warning()["by"], "alice")

    def test_backup_state_shown_without_secrets(self):
        d = self.client().get("/api/security").json()["backup"]
        self.assertEqual(d["schedule"], "off")
        self.assertIn("does not exist", d["password"])


if __name__ == "__main__":
    unittest.main()
