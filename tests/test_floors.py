"""The optional floor label of a site and the count of check-config."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from switch_overview import __main__ as cli
from switch_overview import config, inventory
from switch_overview.store import Store

from . import test_removal

APP = Path(__file__).resolve().parent.parent / "switch_overview" / "static" / "app.js"


class FloorTest(test_removal.Base):
    def sites(self, client):
        return {s["id"]: s for s in client.get("/api/sites").json()["sites"]}

    def test_set_shown_kept_and_cleared(self):
        client = self.begin(admin=True)
        self.assertEqual(client.post("/api/sites/site-a", json={"name": "Site A", "floor": " 3.OG "}).status_code, 200)
        site = self.sites(client)["site-a"]
        self.assertEqual((site["name"], site["plain"], site["floor"]), ("3.OG · Site A", "Site A", "3.OG"))
        self.assertEqual(client.get("/api/switches/sw-1").json()["site"]["name"], "3.OG · Site A")
        client.post("/api/sites/site-a", json={"name": "Site A"})              # not sent: unchanged
        self.restart(client)
        self.assertEqual(self.sites(client)["site-a"]["floor"], "3.OG")
        client.post("/api/sites/site-a", json={"name": "Site A", "floor": ""})
        self.assertEqual(self.sites(client)["site-a"]["name"], "Site A")

    def test_new_site_and_limit(self):
        client = self.begin(admin=True)
        made = client.post("/api/sites", json={"name": "Roof", "floor": "DG"}).json()["site_id"]
        self.assertEqual(self.sites(client)[made]["name"], "DG · Roof")
        self.assertEqual(client.post("/api/sites/site-a", json={"name": "Site A", "floor": "x" * 13}).status_code, 422)
        client.delete(f"/api/sites/{made}")
        client.post("/api/sites", json={"name": "Roof"})
        self.assertEqual(self.sites(client)[made]["floor"], "")

    def test_a_user_limited_to_a_site_may_keep_its_name(self):
        client = self.begin()                                  # may manage switches, is no administrator
        self.assertEqual(client.post("/api/sites/site-a", json={"name": "Site A", "floor": "EG"}).status_code, 200)


class CheckConfigTest(unittest.TestCase):
    def test_counts_switches_of_the_web_ui_and_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "data.db"
            cfg = config.parse({"database": str(database), "discovery": {"networks": ["192.0.2.0/24"]}})
            cli._add_from_web(cfg)
            self.assertFalse(database.exists())
            store = Store(str(database))
            store.discovered_save("192.0.2.7", "sw-new", "M4250", "", "", 0, inventory.DEFAULTS, 1.0)
            store.discovered_place("192.0.2.7", "sw-new", "sw-new", "hall", "Hall")
            store.close()
            cli._add_from_web(cfg)
            self.assertEqual([sw.host for sw in cfg.all_switches()], ["192.0.2.7"])


@unittest.skipUnless(shutil.which("node"), "needs node")
class FloorOrderTest(unittest.TestCase):
    def test_sort_by_floor(self):
        source = APP.read_text(encoding="utf-8")
        start = source.index("function floorRank(")
        function = source[start:source.index("\nconst asTree", start)]
        floors = ["", "DG", "2.OG", "EG", "1. UG", "Annex", "2.UG", "OG", "KG", "3", "-3", "Level 4", "3rd floor"]
        script = f"{function}\nconsole.log(JSON.stringify({json.dumps(floors)}.sort((a, b) => floorRank(a) - floorRank(b))))"
        out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), ["-3", "2.UG", "1. UG", "KG", "EG", "OG", "2.OG", "3", "3rd floor", "Level 4",
                                           "DG", "Annex", ""])


if __name__ == "__main__":
    unittest.main()
