"""Encrypted backups: format, checks, job, destinations, config (python -m unittest -v)."""
import io
import json
import os
import sqlite3
import tarfile
import tempfile
import time
import unittest
from unittest import mock

from switch_overview import __main__ as cli
from switch_overview import backup, config

PW = "a long backup password 1"
FAST = 14                       # scrypt cost for tests (the header carries it)


def make_db(path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (x BLOB)")
    con.executemany("INSERT INTO t VALUES (?)", [(os.urandom(300),) for _ in range(3000)])
    con.execute("CREATE TABLE admin_journal (id INTEGER PRIMARY KEY, ts REAL, source TEXT, admin TEXT, "
                "action TEXT, target TEXT, detail TEXT)")
    con.commit()
    con.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.db = os.path.join(self.d, "data.db")
        make_db(self.db)
        self.conf = os.path.join(self.d, "config.yaml")
        with open(self.conf, "w") as fh:
            fh.write("title: test\n")
        with open(os.path.join(self.d, "otp.key"), "wb") as fh:
            fh.write(b"k" * 44)
        self.pwfile = os.path.join(self.d, "pw")
        with open(self.pwfile, "w") as fh:
            fh.write(PW + "\n")
        os.chmod(self.pwfile, 0o640)
        self.work = os.path.join(self.d, "work")
        os.mkdir(self.work)

    def tearDown(self):
        self.tmp.cleanup()

    def files(self):
        return {"data.db": self.db, "config.yaml": self.conf, "otp.key": os.path.join(self.d, "otp.key")}

    def make(self, name="b.enc"):
        out = os.path.join(self.d, name)
        backup.write_backup(out, self.files(), PW, self.work, FAST)
        return out


class FormatTest(Base):
    def test_round_trip_and_extract(self):
        out = self.make()
        manifest = backup.open_backup(out, PW, None, self.work)
        self.assertEqual(sorted(manifest["files"]), ["config.yaml", "data.db", "otp.key"])
        self.assertEqual(os.listdir(self.work), [])                  # nothing of the check stays
        into = os.path.join(self.d, "into")
        os.mkdir(into, 0o700)
        backup.open_backup(out, PW, into)
        self.assertEqual(sorted(os.listdir(into)), ["config.yaml", "data.db", "otp.key"])
        con = sqlite3.connect(os.path.join(into, "data.db"))
        self.assertEqual(con.execute("SELECT count(*) FROM t").fetchone()[0], 3000)
        con.close()
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o600)

    def test_no_plaintext_in_file(self):
        with open(self.conf, "w") as fh:
            fh.write("title: SECRET-MARKER-123\n")
        with open(self.make(), "rb") as fh:
            data = fh.read()
        self.assertNotIn(b"SECRET-MARKER", data)
        self.assertNotIn(b"SQLite format", data)

    def test_wrong_password_and_any_damage_fail(self):
        out = self.make()
        with open(out, "rb") as fh:
            data = fh.read()
        cases = {"truncated": data[:-100],
                 "one bit": data[:200] + bytes([data[200] ^ 1]) + data[201:],
                 "header": data[:20] + bytes([data[20] ^ 1]) + data[21:], "empty body": data[:backup.HEADER_SIZE]}
        for name, bad in cases.items():
            path = os.path.join(self.d, "bad")
            with open(path, "wb") as fh:
                fh.write(bad)
            with self.subTest(name), self.assertRaises(backup.BackupError):
                backup.open_backup(path, PW, None, self.work)
        with self.assertRaises(backup.BackupError):
            backup.open_backup(out, "another password 99", None, self.work)

    def test_cut_at_a_chunk_boundary(self):
        raw = io.BytesIO()
        enc = backup.EncryptWriter(raw, PW, FAST, chunk=4096)
        enc.write(os.urandom(20000))
        enc.close()
        whole = raw.getvalue()
        reader = io.BufferedReader(backup.DecryptReader(io.BytesIO(whole), PW))
        self.assertEqual(len(reader.read()), 20000)
        cut = whole[:backup.HEADER_SIZE + 2 * (4096 + backup.TAG)]      # whole chunks, the last ones gone
        with self.assertRaises(backup.BackupError):
            io.BufferedReader(backup.DecryptReader(io.BytesIO(cut), PW)).read()

    def test_not_a_backup_and_hostile_header(self):
        path = os.path.join(self.d, "x")
        with open(path, "wb") as fh:
            fh.write(b"PK\x03\x04" + b"0" * 100)
        with self.assertRaisesRegex(backup.BackupError, "not a backup"):
            backup.open_backup(path, PW, None, self.work)
        with open(self.make(), "rb") as fh:
            data = bytearray(fh.read())
        data[11] = 40                                   # log2 N = 40: would need terabytes
        with open(path, "wb") as fh:
            fh.write(data)
        with self.assertRaisesRegex(backup.BackupError, "damaged"):
            backup.open_backup(path, PW, None, self.work)

    def encrypted_tar(self, members):
        raw = io.BytesIO()
        enc = backup.EncryptWriter(raw, PW, FAST)
        with tarfile.open(fileobj=enc, mode="w|gz") as tar:
            for name, body in members:
                info = tarfile.TarInfo(name)
                info.size = len(body)
                tar.addfile(info, io.BytesIO(body))
        enc.close()
        path = os.path.join(self.d, "crafted")
        with open(path, "wb") as fh:
            fh.write(raw.getvalue())
        return path

    def test_unexpected_entries_are_refused(self):
        for name in ("../etc/passwd", "/etc/passwd", "evil.sh", "data.db/../x"):
            with self.subTest(name), self.assertRaisesRegex(backup.BackupError, "unexpected entry"):
                backup.open_backup(self.encrypted_tar([(name, b"x")]), PW, None, self.work)

    def test_checksums_must_match_manifest(self):
        with open(self.db, "rb") as fh:
            body = fh.read()
        manifest = json.dumps({"format": 1, "files": {"data.db": "0" * 64}}).encode()
        path = self.encrypted_tar([("data.db", body), ("manifest.json", manifest)])
        with self.assertRaisesRegex(backup.BackupError, "checksums"):
            backup.open_backup(path, PW, None, self.work)

    def test_damaged_database_is_found(self):
        body = b"SQLite format 3\x00" + b"\x00" * 4000
        import hashlib
        manifest = json.dumps({"files": {"data.db": hashlib.sha256(body).hexdigest()}}).encode()
        with self.assertRaises(backup.BackupError):
            backup.open_backup(self.encrypted_tar([("data.db", body), ("manifest.json", manifest)]), PW, None, self.work)


class PasswordTest(Base):
    def test_policy(self):
        self.assertIn("14", backup.password_problem("short"))
        self.assertIn("different", backup.password_problem("abababababababab"))
        self.assertIsNone(backup.password_problem(PW))

    def test_file(self):
        self.assertEqual(backup.read_password(self.pwfile), PW)
        os.chmod(self.pwfile, 0o644)
        with self.assertRaisesRegex(backup.BackupError, "everybody"):
            backup.read_password(self.pwfile)
        with self.assertRaisesRegex(backup.BackupError, "does not exist"):
            backup.read_password(os.path.join(self.d, "none"))
        with open(self.pwfile, "w") as fh:
            fh.write("weak\n")
        os.chmod(self.pwfile, 0o600)
        with self.assertRaisesRegex(backup.BackupError, "14"):
            backup.read_password(self.pwfile)


class ConfigTest(unittest.TestCase):
    def test_parse(self):
        b = backup.parse({"schedule": "*-*-* 02:00:00", "keep": 3, "destinations": [
            {"type": "local", "path": "/opt/switch-overview/backups"},
            {"type": "nfs", "path": "/mnt/nfs/so"},
            {"type": "scp", "host": "backup.example.org", "user": "bk", "path": "so", "port": 2222},
            {"type": "smb", "share": "//files.example.org/backups", "path": "so/daily"}]})
        self.assertEqual([d.type for d in b.destinations], ["local", "nfs", "scp", "smb"])
        self.assertEqual(b.destinations[2].key, "/etc/switch-overview/backup_ssh_key")
        self.assertEqual(backup.parse(None).schedule, "off")

    def test_refused(self):
        bad = [{"x": 1}, {"keep": 0}, {"keep": True}, {"schedule": "daily\nExecStart=/bin/sh"},
               {"schedule": "daily"},                                        # no destination
               {"destinations": [{"type": "ftp", "path": "/x"}]},
               {"destinations": [{"type": "local", "path": "relative"}]},
               {"destinations": [{"type": "local", "path": "/opt/../etc"}]},
               {"destinations": [{"type": "local", "path": "/opt/x; rm -rf /"}]},
               {"destinations": [{"type": "local", "path": "/opt/x", "host": "h"}]},
               {"destinations": [{"type": "scp", "host": "-oProxyCommand=x", "user": "u", "path": "p"}]},
               {"destinations": [{"type": "scp", "host": "h", "user": "u;id", "path": "p"}]},
               {"destinations": [{"type": "scp", "host": "h", "user": "u", "path": "p", "port": 0}]},
               {"destinations": [{"type": "smb", "share": "files/backups", "path": "p"}]},
               {"destinations": [{"type": "smb", "share": "//f/b", "path": 'a"; !sh'}]}]
        for raw in bad:
            with self.subTest(raw), self.assertRaises(ValueError):
                backup.parse(raw)

    def test_config_key_accepted(self):
        cfg = config.parse({"backup": {"keep": 4}, "auth": {"htpasswd": "/x"}})
        self.assertEqual(backup.parse(cfg.backup).keep, 4)


class JobTest(Base):
    def cfg(self, destinations):
        cfg = config.parse({"database": self.db, "auth": {"htpasswd": "/nonexistent"},
                            "backup": {"password_file": self.pwfile, "keep": 2, "schedule": "*-*-* 02:00:00",
                                       "destinations": destinations}})
        return cfg, backup.parse(cfg.backup)

    def test_local_with_rotation_status_and_journal(self):
        dest = os.path.join(self.d, "dest")
        cfg, bcfg = self.cfg([{"type": "local", "path": dest}])
        names = []
        for n in range(3):
            with mock.patch.object(backup, "file_name", lambda pre, when=None, n=n: f"backup-2026120{n}-020000.tar.gz.enc"):
                status = backup.run(cfg, self.conf, bcfg, log2n=FAST)
            self.assertTrue(status["ok"], status)
            names.append(status["file"])
        self.assertEqual(sorted(os.listdir(dest)), names[1:])            # keep: 2, the oldest went
        backup.open_backup(os.path.join(dest, names[-1]), PW, None, self.work)
        self.assertTrue(backup.read_status(cfg)["ok"])
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT count(*) FROM admin_journal WHERE action='backup_ok'").fetchone()[0], 3)
        con.close()
        self.assertFalse([n for n in os.listdir(self.d) if n.startswith(".backup-")])      # no work dir left

    def test_pre_upgrade_only_into_its_directory(self):
        dest, pre = os.path.join(self.d, "dest"), os.path.join(self.d, "pre")
        cfg, bcfg = self.cfg([{"type": "local", "path": dest}])
        status = backup.run(cfg, self.conf, bcfg, pre_upgrade_dir=pre, log2n=FAST)
        self.assertTrue(status["ok"])
        self.assertTrue(status["file"].endswith("-pre-upgrade.tar.gz.enc"))
        self.assertEqual(os.listdir(pre), [status["file"]])
        self.assertFalse(os.path.exists(dest))
        self.assertIsNone(backup.read_status(cfg))                    # the Security page shows scheduled ones

    def test_failed_destination_is_reported(self):
        dest = os.path.join(self.d, "dest")
        cfg, bcfg = self.cfg([{"type": "local", "path": dest}, {"type": "nfs", "path": os.path.join(self.d, "nfs")}])
        status = backup.run(cfg, self.conf, bcfg, log2n=FAST)
        self.assertFalse(status["ok"])
        self.assertEqual([x["ok"] for x in status["destinations"]], [True, False])
        self.assertIn("not an NFS mount", status["destinations"][1]["error"])
        self.assertFalse(os.path.exists(os.path.join(self.d, "nfs")))       # never written to the local disk

    def test_no_password_no_backup(self):
        os.unlink(self.pwfile)
        cfg, bcfg = self.cfg([{"type": "local", "path": os.path.join(self.d, "dest")}])
        with self.assertRaisesRegex(backup.BackupError, "no backup password"):
            backup.run(cfg, self.conf, bcfg, log2n=FAST)
        self.assertFalse(os.path.exists(os.path.join(self.d, "dest")))

    def test_rotation_names(self):
        names = ["backup-20261201-020000.tar.gz.enc", "backup-20261202-020000.tar.gz.enc",
                 "backup-20261203-020000-pre-upgrade.tar.gz.enc", "other.txt", "backup-20261204-020000.tar.gz.enc"]
        self.assertEqual(backup._rotate_names(names, 2, False), ["backup-20261201-020000.tar.gz.enc"])
        self.assertEqual(backup._rotate_names(names, 1, True), [])

    def test_scp_commands_are_safe(self):
        cfg, bcfg = self.cfg([{"type": "scp", "host": "bk.example.org", "user": "bk", "path": "so dir".replace(" ", "_")}])
        calls = []

        def fake(cmd):
            calls.append(cmd)
            out = "backup-20261201-020000.tar.gz.enc\n" if cmd[0] == "ssh" and "ls" in cmd else ""
            return mock.Mock(returncode=0, stdout=out, stderr="")
        with mock.patch.object(backup, "_run", fake), \
                mock.patch.object(backup, "file_name", lambda pre, when=None: "backup-20261201-020000.tar.gz.enc"):
            status = backup.run(cfg, self.conf, bcfg, log2n=FAST)
        self.assertTrue(status["ok"], status)
        for cmd in calls:
            self.assertIn("StrictHostKeyChecking=yes", cmd)
            self.assertIn("BatchMode=yes", cmd)
        self.assertEqual(calls[1][0], "scp")


class CliTest(Base):
    def test_verify_and_extract(self):
        out = self.make()
        with open(self.conf, "w") as fh:
            fh.write(f"database: {self.db}\nauth: {{htpasswd: /x}}\nbackup: {{password_file: {self.pwfile}}}\n")
        args = ["--config", self.conf, "backup"]
        unprivileged = mock.patch("os.geteuid", lambda: 1000)        # the CLI refuses root
        unprivileged.start()
        self.addCleanup(unprivileged.stop)
        self.assertEqual(cli.main(args + ["verify", out]), 0)
        target = os.path.join(self.d, "restore")
        self.assertEqual(cli.main(args + ["extract", out, target]), 0)
        self.assertEqual(oct(os.stat(target).st_mode & 0o777), "0o700")
        self.assertEqual(cli.main(args + ["schedule"]), 0)
        with mock.patch("sys.stdin", io.StringIO("short")):
            self.assertEqual(backup.main(["check-password"]), 1)
        with mock.patch("sys.stdin", io.StringIO(PW)):
            self.assertEqual(backup.main(["check-password"]), 0)


    def test_backup_run_as_the_installer_calls_it(self):
        with open(self.conf, "w") as fh:
            fh.write(f"database: {self.db}\nauth: {{htpasswd: /x}}\nbackup: {{password_file: {self.pwfile}}}\n")
        dest = os.path.join(self.d, "pre")
        quick = lambda cfg, path, bcfg, pre: run(cfg, path, bcfg, pre, FAST)
        run = backup.run
        with mock.patch("os.geteuid", lambda: 1000), mock.patch.object(backup, "run", quick):
            self.assertEqual(backup.main(["run", "--config", self.conf, "--pre-upgrade-dir", dest]), 0)
        self.assertEqual(len(os.listdir(dest)), 1)


class RequestTest(unittest.TestCase):
    def test_a_request_is_taken_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config.parse({"demo": True, "database": os.path.join(tmp, "t.db"), "sites": []})
            self.assertFalse(backup.take_request(cfg))
            backup.request(cfg)
            self.assertEqual((backup.take_request(cfg), backup.take_request(cfg)), (True, False))
            self.assertFalse(backup.running(cfg))


if __name__ == "__main__":
    unittest.main()
