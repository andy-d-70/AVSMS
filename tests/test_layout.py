import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "switch_overview" / "static"


class Layout(unittest.TestCase):
    def test_legend_text_is_not_styled_as_a_dot(self):
        """0.1.9: a global ".hint" dot style also hit the front panel legend."""
        css = (STATIC / "style.css").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"(^|,)\s*\.hint\b", css, re.M))
