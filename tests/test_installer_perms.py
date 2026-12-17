"""The permission warnings of install.sh, run on throwaway files."""
import getpass
import grp
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

INSTALL = (Path(__file__).resolve().parents[1] / "install.sh").read_text(encoding="utf-8")
START = INSTALL.index("# --- permissions ---")
PART = INSTALL[START:INSTALL.index("if ((!uninstall))", START)]


@unittest.skipUnless(shutil.which("bash") and shutil.which("stat"), "needs bash and GNU stat")
class PermissionTest(unittest.TestCase):
    def test_warns_only_when_more_open_than_expected(self):
        me, group = getpass.getuser(), grp.getgrgid(os.getgid()).gr_name
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "secret file")
            path.write_text("x")
            os.chown(path, -1, os.getgid())
            script = f'set -euo pipefail\n{PART}\nperm "$1" "$2" "$3" 640\necho "count $perm_warnings"'

            def run(mode, owner=me):
                path.chmod(mode)
                return subprocess.run(["bash", "-c", script, "-", str(path), owner, group], check=True,
                                      capture_output=True, text=True).stdout

            for mode in (0o640, 0o600, 0o400):
                self.assertEqual(run(mode), "count 0\n")
            for mode in (0o644, 0o660, 0o666):
                self.assertIn(f"sudo chmod 640 {tmp}/secret\\ file", run(mode))
            self.assertIn("WARNING", run(0o640, "nobody"))
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)          # it changes nothing
            link = Path(tmp, "link")
            link.symlink_to(path)
            out = subprocess.run(["bash", "-c", script, "-", str(link), "nobody", group], check=True,
                                 capture_output=True, text=True).stdout
            self.assertIn("is a link", out)
            self.assertNotIn("sudo", out)

    def tree(self, *find):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name, "app")
        (root / "sub").mkdir(parents=True)
        (root / "backups").mkdir()
        for f in (root / "a.py", root / "sub" / "b.py", root / "backups" / "x.enc"):
            f.write_text("x")
            f.chmod(0o644)
        script = f'set -euo pipefail\n{PART}\nperm_tree "label" "fix it" "$1" {find[0]}\necho "count $perm_warnings"'

        def run():
            return subprocess.run(["bash", "-c", script, "-", str(root)], check=True, capture_output=True, text=True).stdout
        return root, run

    def test_tree_warns_about_open_files_and_changes_nothing(self):
        me = getpass.getuser()
        root, run = self.tree(f"! -type l '(' ! -user {me} -o -perm /022 ')'")
        self.assertEqual(run(), "count 0\n")                       # owned by me, not writable by others
        (root / "sub" / "b.py").chmod(0o666)
        out = run()
        self.assertIn("WARNING: label:", out)
        self.assertIn(str(root / "sub" / "b.py"), out)
        self.assertNotIn("a.py", out)
        self.assertIn("Fix: fix it", out)
        self.assertIn("count 1", out)
        self.assertEqual((root / "sub" / "b.py").stat().st_mode & 0o777, 0o666)

    def test_tree_follows_no_links_and_a_missing_dir_is_fine(self):
        me = getpass.getuser()
        root, run = self.tree(f"! -type l '(' ! -user {me} -o -perm /022 ')'")
        (root / "l").symlink_to("/etc/passwd")                    # a link always shows 777: not a finding
        self.assertEqual(run(), "count 0\n")
        shutil.rmtree(root)
        self.assertEqual(run(), "count 0\n")

    def test_the_public_certificate_and_the_asked_list_are_not_findings(self):
        body = PART[PART.index("check_permissions() {"):]
        self.assertIn("! -name cert.pem", body)                  # public by design (the private key is 600 in a 700 folder)
        self.assertIn("! -name .asked", body)                    # only says which optional questions were asked

    def test_the_installation_checks_are_in_check_permissions(self):
        body = PART[PART.index("check_permissions() {"):]
        for need in ('"$APP_DIR" -path "$BACKUP_DIR" -prune', '"$STATE_DIR" ! -type l ! -name cert.pem', '"$BACKUP_DIR" ! -type l',
                     '"$ETC_DIR" ! -type l', "/etc/systemd/system/$UNIT.service", '"$LOGROTATE"', '"$INSTALL_LOG"'):
            self.assertIn(need, body)


if __name__ == "__main__":
    unittest.main()
