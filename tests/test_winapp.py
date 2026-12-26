import tempfile
import unittest
from pathlib import Path
from unittest import mock

from switch_overview import auth, settings, winapp, winport


class WinAppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)

    def test_first_start_writes_a_config_only_this_computer_can_use(self):
        path = winapp.write_config(self.data, 8999)
        cfg = settings.load(str(path))
        self.assertEqual((cfg.web["listen"], cfg.web["allowed_clients"]), ("127.0.0.1", ["127.0.0.1"]))
        self.assertEqual(cfg.admins, ("admin",))
        with mock.patch.object(auth, "PASSWORD_FLOOR", winapp.PASSWORD_MIN):
            rules = auth.parse(cfg.auth)
        self.assertEqual((rules.otp, rules.password_min), ("optional", 4))
        path.write_text(path.read_text() + "demo: true\n")
        self.assertTrue(settings.load(str(winapp.write_config(self.data, 1))).demo)      # kept

    def test_first_password(self):
        answers = iter(["abc", "correct-horse-battery", "other-words-entirely", "correct-horse-battery",
                        "correct-horse-battery"])
        winapp.first_password(self.data / "htpasswd", ask=lambda _prompt: next(answers))
        self.assertIn("admin:", (self.data / "htpasswd").read_text())

    def test_logs_go_into_their_folder(self):
        (self.data / "app.log").write_text("earlier")
        self.assertEqual((winapp.log_folder(self.data) / "app.log").read_text(), "earlier")
        self.assertFalse((self.data / "app.log").exists())

    def test_lock(self):
        with open(self.data / "l", "a") as one, open(self.data / "l", "a") as two:
            winport.try_lock(one)
            self.assertRaises(OSError, winport.try_lock, two)
            winport.unlock(one)
            winport.try_lock(two)
