"""The translation files (python -m unittest -v)."""
import importlib.util
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "switch_overview" / "static" / "languages"

spec = importlib.util.spec_from_file_location("ui_strings", ROOT / "tools" / "strings.py")
strings = importlib.util.module_from_spec(spec)
spec.loader.exec_module(strings)


def load(name):
    return json.loads((FOLDER / f"{name}.json").read_text(encoding="utf-8"))


class LanguageTest(unittest.TestCase):
    def test_the_english_template_is_current(self):
        """After changing texts: run tools/strings.py, then add the new keys to the other languages."""
        self.assertEqual(list(load("en")), strings.collect())

    def test_every_language_has_the_same_keys_and_values(self):
        english = load("en")
        for path in FOLDER.glob("*.json"):
            other = load(path.stem)
            self.assertEqual(set(other) ^ set(english), set(), path.name)
            for key, value in other.items():
                self.assertEqual(value.count("{}"), key.count("{}"), f"{path.name}: {key}")
                self.assertTrue(value.strip(), f"{path.name}: {key}")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_translator(self):
        script = """
const { translator } = require(process.argv[1]);
const tr = translator({ "Save": "Speichern", "{} switches": "{} Switches", "of {}": "von {}", "{} min ago": "vor {} min",
  "updated {}": "aktualisiert {}", "Delete {}": "{} löschen" });
console.log(JSON.stringify(["Save", "  Save ", "3 switches", "updated 5 min ago", "of Spain", "of 24", "Delete Stage", "Stage Left"].map(tr)));
"""
        out = subprocess.run(["node", "-e", script, str(ROOT / "switch_overview" / "static" / "i18n.js")],
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), ["Speichern", "  Speichern ", "3 Switches", "aktualisiert vor 5 min", "of Spain", "von 24",
                                           "Stage löschen", "Stage Left"])


if __name__ == "__main__":
    unittest.main()
