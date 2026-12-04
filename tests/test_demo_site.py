import json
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
