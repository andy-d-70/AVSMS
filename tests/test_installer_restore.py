"""The restore functions of install.sh, with stand-ins for what needs root and for the app."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

INSTALL = (Path(__file__).resolve().parents[1] / "install.sh").read_text(encoding="utf-8")


def part(first: str, after: str) -> str:
    start = INSTALL.index(first)
    return INSTALL[start:INSTALL.index(after, start)]


# the real functions; chown and "install -o" need root, "app" stands for the check and unpacking of the backup
SCRIPT = "\n".join([
    "set -euo pipefail",
    'cd "$1"; APP_DIR=$1; STATE_DIR=$1/state; CONFIG=$1/etc/config.yaml; USERS=$1/etc/htpasswd',
    "SVC_USER=x; SVC_GROUP=x; interactive=1; mode=systemd; UNIT=unit",
    part("die() {", "# ask VAR"),
    'chown() { :; }; chgrp() { :; }; ETC_DIR=$1/etc; remember() { echo "remember $1"; }; as_user() { "$@"; }',
    'install() { local a=(); while (($#)); do case $1 in -o | -g | -m) shift 2 ;; *) a+=("$1"); shift ;; esac; done; cp -- "${a[@]}"; }',
    'app() { local out=${@: -1}; mkdir "$out"; cp "$APP_DIR"/content/* "$out"/; }',
    'helper() { sed -n "s/^$3: //p" "$2"; }',
    'backup_password_file() { echo "$APP_DIR/etc/backup_password"; }',
    'set_backup_password() { echo "asked for the password" ; echo pw >"$1"; }',
    part("# --- restore ----", "if [[ -n $restore ]]; then\n    ((interactive))"),
    'case $2 in new) restore_new "$3" ;; delete) delete_upload "$3" "$STATE_DIR/data.db" ;; esac'])


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class RestoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(os.path.realpath(tmp.name))
        for name in ("etc", "state/uploads", "content"):
            (self.top / name).mkdir(parents=True)
        self.backup = self.top / "backup.enc"
        self.backup.write_bytes(b"SOBACKUP\x01rest")
        for name, text in (("data.db", "db"), ("otp.key", "key"), ("htpasswd", "users"), ("config.yaml", "demo: true\n")):
            (self.top / "content" / name).write_text(text)

    def run_part(self, what, file):
        return subprocess.run(["bash", "-c", SCRIPT, "-", str(self.top), what, str(file)],
                              capture_output=True, text=True, timeout=60)

    def left_over(self):
        return list((self.top / "etc").glob(".restore.*"))

    def test_a_new_server_gets_the_files_of_the_backup(self):
        out = self.run_part("new", self.backup)
        self.assertEqual(out.returncode, 0, out.stderr)
        for path, text in (("state/data.db", "db"), ("state/otp.key", "key"), ("etc/htpasswd", "users"),
                           ("etc/config.yaml", "demo: true\n")):
            self.assertEqual((self.top / path).read_text(), text, path)
        self.assertIn("remember web", out.stdout)
        self.assertIn("asked for the password", out.stdout)              # for the backups of the new server
        self.assertTrue(self.backup.exists())                            # only an uploaded file is deleted
        self.assertEqual(self.left_over(), [])

    def test_a_database_elsewhere_is_not_restored(self):
        (self.top / "content" / "config.yaml").write_text("database: /srv/other.db\n")
        out = self.run_part("new", self.backup)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("NOT RESTORED", out.stderr)
        self.assertFalse((self.top / "state" / "data.db").exists())
        self.assertEqual(self.left_over(), [])

    def test_another_file_is_not_handed_to_the_service_user(self):
        other = self.top / "shadow"
        other.write_text("root:secret")
        link = self.top / "state" / "uploads" / "backup-20260101-000000.tar.gz.enc"
        link.symlink_to(other)
        out = self.run_part("new", link)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("not a backup", out.stderr)
        self.assertEqual(self.left_over(), [])

    def test_only_an_uploaded_file_is_deleted(self):
        uploaded = self.top / "state" / "uploads" / "backup-20260101-000000.tar.gz.enc"
        uploaded.write_text("x")
        for file in (uploaded, self.backup):
            self.assertEqual(self.run_part("delete", file).returncode, 0)
        self.assertFalse(uploaded.exists())
        self.assertTrue(self.backup.exists())


if __name__ == "__main__":
    unittest.main()
