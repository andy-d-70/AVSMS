import json
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class DemoSiteTest(unittest.TestCase):
    def test_build(self):
        with tempfile.TemporaryDirectory() as out:
            subprocess.run([sys.executable, str(ROOT / "tools" / "build_demo.py"), out], check=True,
                           capture_output=True, timeout=90)
            html = (Path(out) / "index.html").read_text()
            self.assertNotIn('"/static/', html)
            self.assertLess(html.index("static/demo.js"), html.index("static/app.js"))
            for name in html.split('src="')[1:]:
                self.assertTrue((Path(out) / name.split('"')[0]).is_file(), name)
            text = (Path(out) / "static" / "demo-data.js").read_text()
            answers = json.loads(text.removeprefix("window.DEMO = ").rstrip().removesuffix(";"))["answers"]
            for path in ("/api/me", "/api/sites", "/api/switches/stage-left", "/api/vlans/10",
                         "/api/topology?site=", "/api/devices", "/api/discovered", "/api/users"):
                self.assertIn(path, answers)
            self.assertTrue(answers["/api/topology?site="]["links"])       # the map shows a network
            self.assertEqual(answers["/api/me"]["idle_minutes"], 0)
            self.assertNotIn("$2b$", text)                                  # no password hash
            # nothing of the building machine: only example ranges (13.x are made-up firmware versions)
            foreign = {a for a in re.findall(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", text)
                       if not a.startswith(("192.0.2.", "198.51.100.", "203.0.113.", "198.18.", "198.19.",
                                            "255.", "0.", "127.", "13.0."))}
            self.assertEqual(foreign, set())
            self.assertNotIn(socket.gethostname().lower(), text.lower().split('"'))
