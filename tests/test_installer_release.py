"""The release offer of install.sh, run against throwaway git repositories (no network)."""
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


# the real functions; the "new installer" it restarts only says what it got
SCRIPT = "\n".join(['set -euo pipefail', 'APP_DIR=$1; interactive=$2; want_version=$3; uninstall=0; args=(--systemd)',
                    part("die() {", "tmp_config="), part("# ask VAR", "ask_secret() {"),
                    part("# --- newer release", "# --- service account"), 'echo "CONTINUED"'])


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class ReleaseOfferTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.origin, self.app = Path(tmp.name, "origin"), Path(tmp.name, "app")
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"}
        self.env.pop("SO_UPDATED", None)
        self.git(None, "init", "-q", "-b", "main", str(self.origin))
        self.release("v0.1.0-beta", 1)
        self.git(None, "clone", "-q", str(self.origin), str(self.app))

    def git(self, where, *args, env=None):
        command = ["git", *(["-C", str(where)] if where else []), *args]
        return subprocess.run(command, env=env or self.env, check=True, capture_output=True, text=True).stdout.strip()

    def release(self, tag, day):
        (self.origin / "install.sh").write_text(f'echo "NEW {tag} $SO_UPDATED $*"\n')
        self.git(self.origin, "add", "install.sh")
        date = f"2026-01-{day:02d}T12:00:00Z"
        self.git(self.origin, "commit", "-q", "-m", tag, env={**self.env, "GIT_COMMITTER_DATE": date})
        if tag.startswith("v"):
            self.git(self.origin, "tag", tag)

    def offer(self, answer="", interactive=1, want=""):
        return subprocess.run(["bash", "-c", SCRIPT, "-", str(self.app), str(interactive), want],
                              input=answer, env=self.env, capture_output=True, text=True, timeout=60)

    def installed(self):
        return self.git(self.app, "describe", "--tags", "--always")

    def test_nothing_newer(self):
        self.release("unreleased work", 2)              # on main, but no release
        out = self.offer().stdout
        self.assertIn("no newer release", out)
        self.assertIn("CONTINUED", out)
        self.assertEqual(self.installed(), "v0.1.0-beta")

    def test_enter_takes_the_newest_and_restarts(self):
        self.release("v0.1.1-beta", 2)
        self.release("v0.2.0", 3)
        self.release("unreleased work", 4)
        out = self.offer("\n").stdout
        self.assertIn("1) v0.2.0\n  2) v0.1.1-beta\n  0)", out)
        self.assertIn("NEW v0.2.0 1 --systemd", out)
        self.assertNotIn("CONTINUED", out)
        self.assertEqual(self.installed(), "v0.2.0")

    def test_choose_another_or_stay(self):
        self.release("v0.1.1-beta", 2)
        self.release("v0.2.0", 3)
        self.assertIn("CONTINUED", self.offer("9\n0\n").stdout)
        self.assertEqual(self.installed(), "v0.1.0-beta")
        self.assertIn("NEW v0.1.1-beta", self.offer("2\n").stdout)
        self.assertEqual(self.git(self.app, "branch", "--show-current"), "main")     # git pull still works
        self.git(self.app, "pull", "-q", "--ff-only")

    def test_by_name_and_without_a_terminal(self):
        self.release("v0.1.1-beta", 2)
        self.assertEqual(self.offer(interactive=0).stdout.strip(), "CONTINUED")
        self.assertIn("installed already", self.offer(interactive=0, want="v0.1.0-beta").stdout)
        self.assertNotEqual(self.offer(interactive=0, want="v9.9.9").returncode, 0)
        self.assertIn("NEW v0.1.1-beta", self.offer(interactive=0, want="v0.1.1-beta").stdout)
        old = self.offer(interactive=0, want="v0.1.0-beta")                          # never backwards
        self.assertNotEqual(old.returncode, 0)
        self.assertIn("not newer", old.stderr)

    def test_local_changes_and_no_server(self):
        self.release("v0.1.1-beta", 2)
        (self.app / "install.sh").write_text("# mine\n")
        out = self.offer("\n").stdout
        self.assertIn("changed by hand", out)
        self.assertIn("CONTINUED", out)
        self.assertEqual((self.app / "install.sh").read_text(), "# mine\n")
        shutil.rmtree(self.origin)
        out = self.offer("\n").stdout
        self.assertIn("cannot get the release list", out)
        self.assertIn("CONTINUED", out)


if __name__ == "__main__":
    unittest.main()
