"""Colour tags: administrators set them; a tag shows what carries it to its users, to look only."""
import unittest

from . import test_access as ta
from .test_web import PW


class TagTest(unittest.TestCase):
    setUp = ta.AccessTest.setUp
    grant = ta.AccessTest.grant
    everything = ta.AccessTest.everything

    def save(self, tags, items, users, client=None, password=PW):
        return (client or self.boss).post("/api/tags", json={"tags": tags, "items": items, "users": users,
                                                              "own_password": password})

    ROOMS = {"name": "Rooms", "color": "#FFCC00"}

    def vera_gets(self, tag):
        return {"source": "htpasswd", "username": "vera", "tag": tag}

    def test_site_tag_shows_the_site_and_nothing_else(self):
        r = self.save([self.ROOMS], [{"tag": "Rooms", "kind": "site", "item": "open"}], [self.vera_gets("Rooms")])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([s["id"] for s in self.vera.get("/api/sites").json()["sites"]], ["open"])
        text = self.everything(self.vera)
        for secret in ta.SECRETS:
            self.assertNotIn(secret, text)
        self.assertEqual(self.vera.get("/api/switches/vault-core").status_code, 404)
        shown = self.vera.get("/api/sites").json()["sites"][0]
        self.assertEqual(shown["tags"], [{"name": "Rooms", "color": "#ffcc00"}])

    def test_tags_add_to_the_selected_sites(self):
        self.grant(["open"])
        self.save([self.ROOMS], [{"tag": "Rooms", "kind": "site", "item": "vault"}], [self.vera_gets("Rooms")])
        self.assertEqual(sorted(s["id"] for s in self.vera.get("/api/sites").json()["sites"]), ["open", "vault"])

    def test_switch_tag_shows_that_switch_alone_and_only_to_look(self):
        self.save([self.ROOMS], [{"tag": "Rooms", "kind": "switch", "item": "vault-core"}], [self.vera_gets("Rooms")])
        sites = self.vera.get("/api/sites").json()["sites"]
        self.assertEqual([(s["id"], [w["id"] for w in s["switches"]]) for s in sites], [("vault", ["vault-core"])])
        self.assertEqual(self.vera.get("/api/switches/vault-core").status_code, 200)
        self.assertEqual(self.vera.get("/api/switches/front").status_code, 404)
        # looking only: nothing that changes something
        for call in (self.vera.post("/api/switches/vault-core/ports/2/discover"),
                     self.vera.post("/api/sites/vault", json={"name": "x"}),
                     self.vera.delete("/api/sites/vault")):
            self.assertIn(call.status_code, (403, 404), call.url)
        self.assertEqual(self.vera.get("/api/discovered").json()["entries"], [])        # she may discover, but not here
        self.assertEqual(self.vera.post("/api/discovered/check", json={"address": "203.0.113.5", "snmp_from": "vault-core"}).status_code, 422)

    def test_only_administrators_and_only_valid_input(self):
        self.assertEqual(self.vera.get("/api/tags").status_code, 403)
        self.assertEqual(self.save([self.ROOMS], [], [], client=self.vera).status_code, 403)
        self.assertEqual(self.save([self.ROOMS], [], [], password="wrong").status_code, 403)
        for bad in ([{"name": "A", "color": "red"}], [{"name": "", "color": "#112233"}],
                    [{"name": "x" * 25, "color": "#112233"}],
                    [{"name": "A", "color": "#112233"}, {"name": "a", "color": "#445566"}]):
            self.assertEqual(self.save(bad, [], []).status_code, 422, bad)
        # unknown tags, sites and switches are dropped, not stored
        r = self.save([self.ROOMS], [{"tag": "Nope", "kind": "site", "item": "open"},
                                     {"tag": "Rooms", "kind": "site", "item": "no-site"},
                                     {"tag": "Rooms", "kind": "switch", "item": "front"}], [self.vera_gets("Nope")])
        self.assertEqual((r.json()["items"], r.json()["users"]), ([{"tag": "Rooms", "kind": "switch", "item": "front"}], []))

    def test_removing_a_tag_removes_the_access(self):
        self.save([self.ROOMS], [{"tag": "Rooms", "kind": "site", "item": "open"}], [self.vera_gets("Rooms")])
        self.assertEqual(len(self.vera.get("/api/sites").json()["sites"]), 1)
        self.save([], [], [])
        self.assertEqual(self.vera.get("/api/sites").json()["sites"], [])
