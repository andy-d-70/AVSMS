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


if __name__ == "__main__":
    unittest.main()
