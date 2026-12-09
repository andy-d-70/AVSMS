"""The installer's check says why a 403 is fine, and stays quiet about other answers."""
import http.server
import subprocess
import sys
import threading
import unittest
from pathlib import Path

HELPER = Path(__file__).resolve().parent.parent / "deploy" / "setup_helper.py"


class ProbeTest(unittest.TestCase):
    def run_probe(self, status):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(status)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        done = subprocess.run([sys.executable, "-I", str(HELPER), "probe", "http", "127.0.0.1", str(server.server_port)],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def test_403_is_explained(self):
        out = self.run_probe(403)
        self.assertIn("(HTTP 403: expected, 127.0.0.1 is not in web.allowed_clients)", out)

    def test_other_answers_are_plain(self):
        self.assertTrue(self.run_probe(200).endswith("answers (HTTP 200)"))
        self.assertTrue(self.run_probe(404).endswith("answers (HTTP 404)"))


if __name__ == "__main__":
    unittest.main()
