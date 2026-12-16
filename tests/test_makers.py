"""Maker and neighbour patterns, saved device lists, tags that follow a maker."""
import unittest

from switch_overview import makers
from switch_overview.store import Store

from . import test_access as ta
from .test_web import PW


class PatternTest(unittest.TestCase):
    def test_terms_wildcards_and_leaving_out(self):
        fits = makers.matcher("acme, netgear*")
        self.assertTrue(fits("Acme Systems GmbH"))
        self.assertTrue(fits("NETGEAR Inc."))
        self.assertFalse(fits("Axis Communications"))
        self.assertFalse(makers.matcher("gear*")("Netgear"))              # a wildcard term must match the whole name
        self.assertTrue(makers.matcher("*gear")("Netgear"))
        self.assertTrue(makers.matcher("n?tgear")("Netgear"))
        self.assertTrue(makers.matcher("axis|acme")("Acme"))
        both = makers.matcher("axis, -axis bar")
        self.assertTrue(both("Axis Communications"))
        self.assertFalse(both("Axis Bar Systems"))
        self.assertTrue(makers.matcher("!acme")("Axis"))                  # only leaving out: all the others
        self.assertFalse(makers.matcher("!acme")("Acme"))

    def test_nothing_fits_an_empty_pattern_or_name(self):
        for text in ("", "  ", ",|", "-"):
            self.assertFalse(makers.matcher(text)("Acme"), text)
        self.assertFalse(makers.matcher("acme")(""))

    def test_odd_input_is_harmless(self):
        self.assertFalse(makers.matcher("(" * 50 + "[" * 50)("Acme"))     # no regular expression of the user's
        self.assertTrue(makers.matcher("a.c")("a.c"))
        self.assertFalse(makers.matcher("a.c")("abc"))
        import time
        started = time.monotonic()
        makers.matcher(", ".join(["*a" * 20 + "*b"] * 20))("a" * 5000)           # no catastrophic backtracking
        self.assertLess(time.monotonic() - started, 2)
        self.assertTrue(makers.matcher("*a*b*c")("xxaxxbxxc"))
        self.assertFalse(makers.matcher("*a*b*c")("xxaxxcxxb"))
        self.assertTrue(makers.matcher("a?me*")("ACME Systems"))
        self.assertTrue(makers.matcher("**")("x"))


class PaintTest(unittest.TestCase):
    def test_tags_follow_the_maker(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            store = Store(os.path.join(d, "t.db"))
            store.tags_replace({"Audio": "#112233", "Cams": "#445566"}, [], [], None, [("Audio", "acme, -acme x"), ("Cams", "axis*"), ("Gone", "a")])
            self.assertEqual(sorted(store.tag_makers_all()), [("Audio", "acme, -acme x"), ("Cams", "axis*")])   # a rule of an unknown tag is dropped
            items = [{"vendor": "Acme Systems"}, {"vendor": "Acme X"}, {"vendor": "Axis"}, {"vendor": ""}]
            makers.paint(store, items)
            self.assertEqual([[t["name"] for t in i.get("tags", [])] for i in items], [["Audio"], [], ["Cams"], []])
            store.tags_replace({"Audio": "#112233"}, [], [], None, None)              # leaving makers out keeps them, minus removed tags
            self.assertEqual(store.tag_makers_all(), [("Audio", "acme, -acme x")])


class ApiTest(unittest.TestCase):
    setUp = ta.AccessTest.setUp
    grant = ta.AccessTest.grant

    ROOMS = {"name": "Rooms", "color": "#FFCC00"}

    def test_saved_lists_are_private_unless_an_admin_shares(self):
        r = self.vera.post("/api/lists", json={"name": "Cams", "mode": "maker", "query": "axis*", "vlan": 20})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([(l["name"], l["vlan"], l["shared"], l["mine"]) for l in r.json()["lists"]], [("Cams", 20, False, True)])
        self.assertEqual(self.boss.get("/api/lists").json()["lists"], [])            # not anybody else's
        r = self.boss.post("/api/lists", json={"name": "All cores", "mode": "neighbour", "query": "core*", "shared": True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(sorted(l["name"] for l in self.vera.get("/api/lists").json()["lists"]), ["All cores", "Cams"])
        self.assertEqual(self.vera.post("/api/lists", json={"name": "x", "mode": "maker", "query": "a", "shared": True}).status_code, 403)
        shared = next(l for l in self.vera.get("/api/lists").json()["lists"] if l["shared"])
        self.assertFalse(shared["mine"])
        self.assertEqual(self.vera.delete(f"/api/lists/{shared['id']}").status_code, 404)    # not hers to delete
        mine = next(l for l in self.vera.get("/api/lists").json()["lists"] if not l["shared"])
        self.assertEqual(self.vera.delete(f"/api/lists/{mine['id']}").status_code, 200)
        self.assertEqual(self.boss.delete(f"/api/lists/{shared['id']}").status_code, 200)

    def test_same_name_replaces_and_input_is_checked(self):
        for query in ("a", "b"):
            r = self.vera.post("/api/lists", json={"name": "cams", "mode": "maker", "query": query})
        self.assertEqual([l["query"] for l in r.json()["lists"]], ["b"])
        for bad in ({"name": "", "mode": "maker", "query": "a"}, {"name": "n", "mode": "other", "query": "a"},
                    {"name": "n", "mode": "maker", "query": ""}, {"name": "n", "mode": "maker", "query": "a", "vlan": 5000},
                    {"name": "n", "mode": "maker", "query": "a", "extra": 1}):
            self.assertEqual(self.vera.post("/api/lists", json=bad).status_code, 422, bad)

    def test_maker_patterns_on_tags(self):
        body = {"tags": [self.ROOMS], "items": [], "users": [], "own_password": PW}
        r = self.boss.post("/api/tags", json={**body, "makers": [{"tag": "Rooms", "pattern": "acme*, -acme x"}, {"tag": "No", "pattern": "a"}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["makers"], [{"tag": "Rooms", "pattern": "acme*, -acme x"}])
        r = self.boss.post("/api/tags", json=body)                                   # no "makers": unchanged
        self.assertEqual(len(r.json()["makers"]), 1)
        r = self.boss.post("/api/tags", json={**body, "tags": [], "makers": []})
        self.assertEqual(r.json()["makers"], [])
        self.assertEqual(self.boss.post("/api/tags", json={**body, "makers": [{"tag": "Rooms", "pattern": ""}]}).status_code, 422)

    def test_vendor_search_by_neighbour_answers_for_everybody_in_their_view(self):
        self.assertEqual(self.boss.post("/api/security/features/htpasswd/vera", json={"features": ["vendors"]}).status_code, 200)
        for by in ("maker", "neighbour", "other"):
            r = self.vera.get(f"/api/vendors?by={by}&q=core*")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["by"], "neighbour" if by == "neighbour" else "maker")
            self.assertIn("neighbours", r.json())


if __name__ == "__main__":
    unittest.main()
