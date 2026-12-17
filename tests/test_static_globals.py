"""The scripts of the web page share one global scope: a function name used twice silently replaces the first one."""
import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "switch_overview" / "static"


class GlobalNamesTest(unittest.TestCase):
    def test_no_function_name_is_defined_in_two_scripts(self):
        seen: dict[str, str] = {}
        clashes = []
        for script in sorted(STATIC.glob("*.js")):
            for name in re.findall(r"^(?:async\s+)?function\s+([A-Za-z0-9_$]+)", script.read_text(encoding="utf-8"), re.M):
                if name in seen and seen[name] != script.name:
                    clashes.append(f"{name}: {seen[name]} and {script.name}")
                seen.setdefault(name, script.name)
        self.assertEqual(clashes, [])


if __name__ == "__main__":
    unittest.main()
