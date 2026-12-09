"""'What's new': the notes of the running release, from docs/WHATS-NEW.md."""
import unittest

from switch_overview import __version__, news


class NewsTest(unittest.TestCase):
    def test_parse(self):
        found = news.parse("# t\n\nintro\n\n## 1.0\n### A `thing`\nOne **line**.\n\nTwo.\n### B\nx\n## 0.9\n### C\ny\n")
        self.assertEqual([r["version"] for r in found], ["1.0", "0.9"])
        self.assertEqual(found[0]["topics"][0], {"title": "A thing", "text": ["One line.", "Two."]})
        self.assertEqual(len(found[0]["topics"]), 2)

    def test_the_shipped_file_has_notes_for_the_running_version(self):
        found = news.releases()
        self.assertIn(__version__, [r["version"] for r in found], "write the notes for this release in docs/WHATS-NEW.md")
        for release in found:
            self.assertTrue(release["topics"], release["version"])
            for topic in release["topics"]:
                self.assertTrue(topic["text"], topic["title"])


if __name__ == "__main__":
    unittest.main()
