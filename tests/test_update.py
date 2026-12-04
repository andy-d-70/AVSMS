"""Update check (no network)."""
import http.client
import tempfile
import unittest

from fastapi.testclient import TestClient

from switch_overview import __version__, demo, update
from switch_overview.web import create_app

from .test_web import PW, make_cfg


class VersionTest(unittest.TestCase):
    def test_order(self):
        tags = ["v0.1.0-alpha", "v0.1.0-beta", "v0.1.0-beta.2", "v0.1.0-rc1", "v0.1.0", "0.1.1-beta", "v0.2"]
        self.assertEqual(sorted(reversed(tags), key=update.version_key), tags)
        for bad in (None, "", "latest", "v1.0/../..", "v1.0.0\n", "v1.0-dev"):
            self.assertIsNone(update.version_key(bad), bad)
        self.assertIsNotNone(update.version_key(__version__))
        self.assertEqual(update.newest([{"tag_name": "v9.0", "draft": True}, {"tag_name": "x"},
                                        {"tag_name": "v0.3"}, {"tag_name": "v0.2"}, 5]), "v0.3")
        self.assertEqual(update.newest({"message": "rate limit"}), "")


class ApiTest(unittest.TestCase):
    def client(self, releases, admins):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg, _ = make_cfg(tmp.name)
        cfg.admins = admins
        self.asked = 0

        def fetch():
            self.asked += 1
            if isinstance(releases, Exception):
                raise releases
            return releases

        client = TestClient(create_app(cfg, poll_fn=demo.poll_switch, releases_fn=fetch),
                            base_url="http://testserver", client=("192.0.2.50", 1))
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        self.assertEqual(client.post("/api/update-check").status_code, 401)
        client.post("/api/login", json={"username": "alice", "password": PW})
        return client

    def test_check(self):
        client = self.client([{"tag_name": "v99.0.0", "html_url": "https://evil.example"}], ("alice",))
        self.assertEqual(self.asked, 0)                       # never without a click
        self.assertEqual(client.post("/api/update-check", headers={"Origin": "https://evil.example"}).status_code, 403)
        for _ in range(2):
            r = client.post("/api/update-check").json()
        self.assertEqual((r["latest"], r["newer"], r["url"]), ("99.0.0", True, update.PAGE + "v99.0.0"))
        self.assertEqual(self.asked, 1)                       # cached

    def test_viewer_and_failure(self):
        client = self.client([], ())
        self.assertEqual((client.post("/api/update-check").status_code, self.asked), (403, 0))
        client = self.client(OSError("blocked"), ("alice",))
        self.assertEqual(client.post("/api/update-check").status_code, 502)
        client = self.client(http.client.IncompleteRead(b""), ("alice",))
        self.assertEqual(client.post("/api/update-check").status_code, 502)


if __name__ == "__main__":
    unittest.main()
