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

    def test_add_replace_and_remove_on_one_site(self):
        self.save([self.ROOMS], [], [self.vera_gets("Rooms")])
        post = lambda body, who=None: (who or self.boss).post("/api/sites/open/tags", json=body)
        self.assertEqual(post({"add": "rooms"}, self.vera).status_code, 403)
        self.assertEqual(post({"add": "rooms"}).status_code, 200)
        data = self.boss.get("/api/tags").json()
        self.assertEqual(data["items"], [{"tag": "Rooms", "kind": "site", "item": "open"}])
        self.assertEqual(post({"remove": "Rooms", "add": "Stage", "color": "#112233"}).status_code, 200)
        data = self.boss.get("/api/tags").json()
        self.assertEqual([i["tag"] for i in data["items"]], ["Stage"])
        self.assertEqual(len(data["users"]), 1, "who may see a tag stays as it was")
        self.assertEqual(post({"remove": "Stage"}).status_code, 200)
        self.assertEqual(self.boss.get("/api/tags").json()["items"], [])
        for bad in ({}, {"add": "New"}, {"add": "New", "color": "red"}):
            self.assertEqual(post(bad).status_code, 422, bad)

    def test_only_administrators_and_only_valid_input(self):
        self.assertEqual(self.vera.get("/api/tags").status_code, 403)
        self.assertEqual(self.save([self.ROOMS], [], [], client=self.vera).status_code, 403)
        for bad in ([{"name": "A", "color": "red"}], [{"name": "", "color": "#112233"}],
                    [{"name": "x" * 25, "color": "#112233"}],
                    [{"name": "A", "color": "#112233"}, {"name": "a", "color": "#445566"}]):
            self.assertEqual(self.save(bad, [], []).status_code, 422, bad)
        # unknown tags, sites and switches are dropped, not stored
        r = self.save([self.ROOMS], [{"tag": "Nope", "kind": "site", "item": "open"},
                                     {"tag": "Rooms", "kind": "site", "item": "no-site"},
                                     {"tag": "Rooms", "kind": "switch", "item": "front"}], [self.vera_gets("Nope")])
        self.assertEqual((r.json()["items"], r.json()["users"]), ([{"tag": "Rooms", "kind": "switch", "item": "front"}], []))

    def test_order_of_the_tags(self):
        both = [self.ROOMS, {"name": "Audio", "color": "#3e63dd"}]
        self.save(both, [{"tag": t["name"], "kind": "site", "item": "open"} for t in both], [self.vera_gets("Rooms")])
        names = lambda: [t["name"] for t in self.vera.get("/api/sites").json()["sites"][0]["tags"]]
        self.assertEqual(names(), ["Audio", "Rooms"])
        self.assertEqual(self.vera.post("/api/order/tags", json={"tags": ["Rooms"]}).status_code, 403)
        r = self.boss.post("/api/order/tags", json={"tags": ["Rooms", "Gone", "Audio", "Rooms"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(names(), ["Rooms", "Audio"])
        self.boss.delete("/api/order")                       # the order of sites is reset on its own
        self.assertEqual(names(), ["Rooms", "Audio"])

    def test_removing_a_tag_removes_the_access(self):
        self.save([self.ROOMS], [{"tag": "Rooms", "kind": "site", "item": "open"}], [self.vera_gets("Rooms")])
        self.assertEqual(len(self.vera.get("/api/sites").json()["sites"]), 1)
        self.save([], [], [])
        self.assertEqual(self.vera.get("/api/sites").json()["sites"], [])


class TagGroupTest(unittest.TestCase):
    """A directory group can be given a tag, like a user."""
    setUp = ta.AccessTest.setUp
    save = TagTest.save
    ROOMS = TagTest.ROOMS

    def vera_group(self, tag, group="CN=Rooms,OU=Groups,DC=example,DC=org"):
        return {"source": "ldap", "group": group, "tag": tag}

    def visible(self, groups, source="ldap"):
        from switch_overview import tags
        from switch_overview.store import Store
        store = Store(self.cfg.database)
        self.addCleanup(store.close) if hasattr(store, "close") else None
        user = {"source": source, "username": "nobody", "groups": groups}
        return tags.visible(self.cfg, store, user)

    def test_members_of_the_group_see_what_carries_the_tag(self):
        r = self.save([self.ROOMS], [{"tag": "Rooms", "kind": "site", "item": "open"}], [])
        self.assertEqual(r.json()["groups"], [])
        r = self.boss.post("/api/tags", json={"tags": [self.ROOMS], "items": [{"tag": "Rooms", "kind": "site", "item": "open"}],
                                              "users": [], "groups": [self.vera_group("Rooms")], "own_password": PW})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["groups"], [{"source": "ldap", "group": "cn=rooms,ou=groups,dc=example,dc=org", "tag": "Rooms"}])
        self.assertEqual(self.visible(["cn=rooms,ou=groups,dc=example,dc=org"]), ({"open"}, set()))
        self.assertEqual(self.visible(["cn=others"]), (set(), set()))
        self.assertEqual(self.visible([]), (set(), set()))
        self.assertEqual(self.visible(["cn=rooms,ou=groups,dc=example,dc=org"], source="oidc"), (set(), set()))   # another directory

    def test_leaving_groups_out_keeps_them_and_removing_the_tag_drops_them(self):
        self.boss.post("/api/tags", json={"tags": [self.ROOMS], "items": [], "users": [], "groups": [self.vera_group("Rooms")], "own_password": PW})
        r = self.save([self.ROOMS], [], [])                         # no "groups": unchanged
        self.assertEqual(len(r.json()["groups"]), 1)
        r = self.save([], [], [])                                   # the tag is gone: so is the grant
        self.assertEqual(r.json()["groups"], [])
        r = self.boss.post("/api/tags", json={"tags": [self.ROOMS], "items": [], "users": [],
                                              "groups": [self.vera_group("Nope")], "own_password": PW})
        self.assertEqual(r.json()["groups"], [])                    # unknown tag dropped

    def test_only_directory_sources(self):
        r = self.boss.post("/api/tags", json={"tags": [self.ROOMS], "items": [], "users": [],
                                              "groups": [{"source": "local", "group": "x", "tag": "Rooms"}], "own_password": PW})
        self.assertEqual(r.status_code, 422)
