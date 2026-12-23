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
                    'CONFIG=$1.config',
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
        self.config = Path(f"{self.app}.config")                # an installation that exists
        self.config.write_text("demo: true\n")

    def git(self, where, *args, env=None):
        command = ["git", *(["-C", str(where)] if where else []), *args]
        return subprocess.run(command, env=env or self.env, check=True, capture_output=True, text=True).stdout.strip()

    def release(self, tag, day):
        (self.origin / "install.sh").write_text(f'echo "NEW {tag} $SO_UPDATED $*"\n')
        if tag.startswith("v"):                          # the code knows its release, as switch_overview/__init__.py does
            (self.origin / "switch_overview").mkdir(exist_ok=True)
            (self.origin / "switch_overview" / "__init__.py").write_text(f'__version__ = "{tag[1:]}"\n')
        self.git(self.origin, "add", "-A")
        date = f"2026-01-{day:02d}T12:00:00Z"
        self.git(self.origin, "commit", "-q", "-m", tag, env={**self.env, "GIT_COMMITTER_DATE": date})
        if tag.startswith("v"):
            self.git(self.origin, "tag", tag)

    def offer(self, answer="", interactive=1, want=""):
        return subprocess.run(["bash", "-c", SCRIPT, "-", str(self.app), str(interactive), want],
                              input=answer, env=self.env, capture_output=True, text=True, timeout=60)

    def installed(self):
        return self.git(self.app, "describe", "--tags", "--always")

    def test_nothing_newer_stops_by_default(self):
        out = self.offer("\n").stdout                                   # Enter
        self.assertIn("nothing newer", out)
        self.assertIn("Stopped, nothing was changed", out)
        self.assertNotIn("CONTINUED", out)
        self.assertIn("CONTINUED", self.offer("y\n").stdout)             # the installation checks on request
        self.assertNotIn("CONTINUED", self.offer("n\n").stdout)
        self.assertEqual(self.installed(), "v0.1.0-beta")

    def test_a_first_installation_goes_on_without_asking(self):
        self.config.unlink()
        out = self.offer("").stdout
        self.assertIn("nothing newer", out)
        self.assertIn("CONTINUED", out)

    def test_the_development_version_is_offered_and_never_recommended(self):
        self.release("unreleased work", 2)                              # on main, but no release
        out = self.offer("\n").stdout                                   # Enter = the default
        self.assertIn("d) development version: 1 newer commit(s)", out)
        self.assertIn("0) stay on the installed one   <- recommended", out)
        self.assertIn("CONTINUED", out)
        self.assertEqual(self.installed(), "v0.1.0-beta")
        out = self.offer("d\n").stdout                                  # chosen by hand
        self.assertIn("switched to the development version (main)", out)
        self.assertEqual(self.git(self.app, "log", "-1", "--format=%s"), "unreleased work")

    def test_quit_is_possible_when_something_newer_is_offered(self):
        self.release("v0.2.0-beta", 2)
        before = self.installed()
        done = self.offer("q\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("q) quit, change nothing", done.stdout)
        self.assertIn("Stopped, nothing was changed", done.stdout)
        self.assertNotIn("switched to", done.stdout)
        self.assertEqual(self.installed(), before)

    def test_a_release_stays_the_default_when_main_is_ahead_too(self):
        self.release("v0.2.0", 2)
        self.release("unreleased work", 3)
        out = self.offer("\n").stdout
        self.assertRegex(out, r"1\) v0\.2\.0 +stable[^\n]*recommended")
        self.assertIn("d) development version", out)
        self.assertEqual(self.installed(), "v0.2.0")

    def test_the_backup_comes_after_the_release_check(self):
        call = INSTALL.index("pre_backup\n", INSTALL.index("# --- service account"))
        self.assertGreater(call, INSTALL.index("|| offer_release\n"))      # nothing is written when you only look for news

    def test_looking_for_news_writes_nothing(self):
        before = self.git(self.app, "status", "--porcelain")
        self.offer()
        self.assertEqual(self.git(self.app, "status", "--porcelain"), before)

    def test_enter_takes_the_newest_and_restarts(self):
        self.release("v0.1.1-beta", 2)
        self.release("v0.2.0", 3)
        self.release("unreleased work", 4)
        out = self.offer("\n").stdout
        self.assertRegex(out, r"1\) v0\.2\.0 +stable.*recommended\n  2\) v0\.1\.1-beta +pre-release")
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

    def test_on_the_newest_stable_release_staying_is_recommended(self):
        self.release("v0.2.0", 2)
        self.release("v0.3.0-beta", 3)
        self.git(self.app, "pull", "-q", "--ff-only")
        self.git(self.app, "reset", "-q", "--hard", "v0.2.0")
        out = self.offer("\n").stdout                       # Enter = the recommendation
        self.assertIn("1) v0.3.0-beta   pre-release", out)
        self.assertIn("0) stay on the installed one   <- recommended", out)
        self.assertIn("CONTINUED", out)
        self.assertEqual(self.installed(), "v0.2.0")
        self.assertIn("NEW v0.3.0-beta", self.offer("1\n").stdout)         # the user decides

    def test_a_stable_release_is_preferred_to_a_newer_pre_release(self):
        self.release("v0.2.0", 2)
        self.release("v0.3.0-beta", 3)
        out = self.offer("\n").stdout
        self.assertRegex(out, r"1\) v0\.3\.0-beta +pre-release[^\n]*\n  2\) v0\.2\.0 +stable[^\n]*recommended")
        self.assertIn("NEW v0.2.0", out)
        self.assertEqual(self.installed(), "v0.2.0")

    def test_without_any_stable_release_the_newest_pre_release_is_recommended(self):
        self.release("v0.1.1-beta", 2)
        self.release("v0.2.0-beta", 3)
        out = self.offer("\n").stdout
        self.assertIn("none yet", out)
        self.assertRegex(out, r"1\) v0\.2\.0-beta +pre-release.*recommended")
        self.assertEqual(self.installed(), "v0.2.0-beta")

    def test_a_pre_release_sorts_before_its_stable_release(self):
        self.release("v0.2.0-beta", 2)
        self.release("v0.2.0", 3)
        self.release("v0.10.0-beta", 4)
        out = self.offer("0\n").stdout
        self.assertRegex(out, r"1\) v0\.10\.0-beta.*\n  2\) v0\.2\.0 .*\n  3\) v0\.2\.0-beta")

    def test_a_tag_that_moved_does_not_stop_the_offer(self):
        self.release("v0.1.1-beta", 2)
        self.git(self.app, "fetch", "-q", "--tags", "origin")
        self.git(self.origin, "commit", "-q", "--amend", "-m", "v0.1.1-beta again")
        self.git(self.origin, "tag", "-f", "v0.1.1-beta")
        out = self.offer("\n").stdout
        self.assertNotIn("cannot get the release list", out)
        self.assertIn("NEW v0.1.1-beta", out)

    def rewrite(self):
        """The server's history is replaced (new hashes for everything), a release follows."""
        self.git(self.origin, "commit", "-q", "--amend", "-m", "v0.1.0-beta rewritten")
        self.git(self.origin, "tag", "-f", "v0.1.0-beta")
        self.release("v0.2.0-beta", 2)

    def test_rewritten_history_is_explained_and_the_release_taken(self):
        self.rewrite()
        out = self.offer("\n\n").stdout                    # the release, then "Continue" (yes)
        self.assertIn("history was rewritten", out)
        self.assertIn("NEW v0.2.0-beta", out)
        self.assertEqual(self.installed(), "v0.2.0-beta")

    def test_rewritten_history_can_be_declined(self):
        self.rewrite()
        out = self.offer("1\nn\n").stdout
        self.assertIn("not switched to v0.2.0-beta", out)
        self.assertIn("CONTINUED", out)
        self.assertEqual(self.git(self.app, "log", "-1", "--format=%s"), "v0.1.0-beta")

    def test_rewritten_history_never_throws_away_local_commits(self):
        self.git(self.app, "commit", "-q", "--allow-empty", "-m", "my own work")
        self.rewrite()
        out = self.offer("\n").stdout
        self.assertIn("not on the server", out)
        self.assertIn("CONTINUED", out)
        self.assertEqual(self.git(self.app, "log", "-1", "--format=%s"), "my own work")

    def test_rewritten_history_without_a_terminal_says_what_to_do(self):
        self.rewrite()
        out = self.offer(interactive=0, want="v0.2.0-beta")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("reset --hard v0.2.0-beta", out.stderr)
        self.assertEqual(self.git(self.app, "log", "-1", "--format=%s"), "v0.1.0-beta")


    def test_the_old_address_is_replaced(self):
        function = part("moved_repo() {", "offer_release() {")
        for old, new in (("https://github.com/andy-d-70/netgear-avline-visualizer.git", "https://github.com/andy-d-70/av-switch-management.git"),
                         ("https://github.com/andy-d-70/AVSMS.git", "https://github.com/andy-d-70/av-switch-management.git"),
                         ("git@github.com:andy-d-70/netgear-avline-visualizer", "git@github.com:andy-d-70/av-switch-management.git"),
                         ("https://github.com/someone/netgear-avline-visualizer.git", None),
                         ("https://github.com/andy-d-70/netgear-avline-visualizer-old.git", None)):
            self.git(self.app, "remote", "set-url", "origin", old)
            script = 'repo() { git -C "$APP_DIR" "$@"; }; APP_DIR=$1\n' + function + "moved_repo"
            subprocess.run(["bash", "-c", script, "-", str(self.app)], env=self.env, check=True, capture_output=True)
            self.assertEqual(self.git(self.app, "config", "--get", "remote.origin.url"), new or old)


if __name__ == "__main__":
    unittest.main()
