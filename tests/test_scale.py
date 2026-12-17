"""What keeps a large installation calm: the device index is not rebuilt for every poll, full reads are limited (python -m unittest -v)."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from switch_overview import clients
from switch_overview.store import Store


class IndexCacheTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(str(Path(tmp.name, "s.db")))
        self.addCleanup(self.store.close)
        clients._raw_cache.update({"store": None, "gen": -1, "at": 0.0, "cost": 0.0})
        self.builds = 0
        real = self.store.snapshots_all

        def counted():
            self.builds += 1
            time.sleep(0.05)                                       # a rebuild that costs something
            return real()
        self.store.snapshots_all = counted

    def poll(self):
        self.store.save_ok("one", time.time(), {"ports": []}, 0.1)

    def test_a_poll_makes_the_next_search_rebuild_when_a_rebuild_is_cheap(self):
        self.poll()
        clients._raw(self.store)
        self.assertEqual(self.builds, 1)
        clients._raw(self.store)                                  # nothing new: cached
        self.assertEqual(self.builds, 1)
        clients._raw_cache["cost"] = 0.0                          # a rebuild is almost free: always fresh
        self.poll()
        clients._raw(self.store)
        self.assertEqual(self.builds, 2)

    def test_many_polls_do_not_rebuild_again_and_again(self):
        self.poll()
        clients._raw(self.store)
        clients._raw_cache["cost"] = 0.5                          # a big installation: a rebuild takes half a second
        for _ in range(20):
            self.poll()                                           # a poll finishes every moment
            clients._raw(self.store)
        self.assertEqual(self.builds, 1)                          # the data is at most ~10 s old
        clients._raw_cache["at"] -= 11
        clients._raw(self.store)
        self.assertEqual(self.builds, 2)

    def test_another_store_never_gets_the_cached_data_of_this_one(self):
        self.poll()
        clients._raw(self.store)
        clients._raw_cache["cost"] = 0.5
        other = Store(str(Path(self.store._path if hasattr(self.store, "_path") else tempfile.mkdtemp(), "o.db")))
        self.addCleanup(other.close)
        self.assertEqual(clients._raw(other)[2], {})              # its own (empty) data, not the cached rows of the first store

    def test_the_wait_is_never_longer_than_the_limit(self):
        self.poll()
        clients._raw(self.store)
        clients._raw_cache["cost"] = 100.0
        self.poll()
        clients._raw_cache["at"] -= clients.RAW_STALE_MAX_S + 1
        clients._raw(self.store)
        self.assertEqual(self.builds, 2)


class FullReadLimitTest(unittest.TestCase):
    def test_at_most_two_full_reads_at_the_same_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp, "s.db")))
            self.addCleanup(store.close)
            store.save_ok("one", time.time(), {"ports": []}, 0.1)
            active, peak, lock = [0], [0], threading.Lock()
            real_loads = __import__("json").loads

            def slow_loads(text, *a, **k):
                with lock:
                    active[0] += 1
                    peak[0] = max(peak[0], active[0])
                time.sleep(0.1)
                with lock:
                    active[0] -= 1
                return real_loads(text, *a, **k)

            with mock.patch("switch_overview.store.json.loads", slow_loads):
                threads = [threading.Thread(target=store.snapshots_all) for _ in range(6)]
                [t.start() for t in threads]
                [t.join() for t in threads]
            self.assertLessEqual(peak[0], 2)
            self.assertEqual(sorted(store.snapshots_all()), ["one"])


if __name__ == "__main__":
    unittest.main()
