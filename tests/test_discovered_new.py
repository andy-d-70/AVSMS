"""Discovered switches: the first sighting is kept (for the "new" tag), and a new switch is announced, a few per hour at most."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from switch_overview.store import Store


def save(store, host, when, name="sw"):
    return store.discovered_save(host, name, "M4250", "descr", "(scan)", 0, "@defaults", when)


class FirstSightingTest(unittest.TestCase):
    def test_the_first_time_is_kept_and_a_second_sighting_is_not_new(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp) / "db"))
            self.assertTrue(save(store, "192.0.2.5", 1000))
            self.assertFalse(save(store, "192.0.2.5", 5000))
            row = store.discovered_all()[0]
            self.assertEqual((row["first_at"], row["found_at"]), (1000, 5000))

    def test_an_old_database_counts_what_it_has_as_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "db")
            store = Store(path)
            save(store, "192.0.2.5", 1234)
            store._db.commit()
            db = sqlite3.connect(path)
            db.execute("ALTER TABLE discovered DROP COLUMN first_at")           # the schema of before
            db.commit()
            db.close()
            again = Store(path)
            self.assertEqual(again.discovered_all()[0]["first_at"], 1234)


class AnnouncementTest(unittest.TestCase):
    def test_at_most_twenty_an_hour(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp) / "db"))
            for i in range(30):
                store.discovered_note(f"192.0.2.{i}", "sw", 1000 + i)
            notes = [m for m in store.messages_all() if m["topic"] == "discovered"]
            self.assertEqual(len(notes), Store.DISCOVERED_NOTES_PER_HOUR)
            store.discovered_note("192.0.2.99", "later", 1000 + 7200)           # the next hour
            self.assertEqual(len([m for m in store.messages_all() if m["topic"] == "discovered"]), Store.DISCOVERED_NOTES_PER_HOUR + 1)
            self.assertTrue(any("(192.0.2.99)" in m["text"] for m in store.messages_all() if m["topic"] == "discovered"))


if __name__ == "__main__":
    unittest.main()
