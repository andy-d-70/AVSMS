import tempfile
import time
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from switch_overview import auth, config, store, web

PASSWORD = "correct-horse-battery"
ORIGIN = {"origin": "http://testserver"}


class IntercomTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ht = Path(tmp.name) / "htpasswd"
        for name in ("boss", "audio", "video"):
            auth.set_htpasswd_user(ht, name, PASSWORD, rounds=10)
        cfg = config.parse({
            "web": {"allowed_clients": ["192.0.2.0/24"], "secure_cookies": False},
            "database": str(Path(tmp.name) / "o.db"),
            "auth": {"htpasswd": str(ht), "otp": "off"},
            "admins": ["boss"],
            "sites": [{"name": "Hall", "switches": [{"name": "one", "host": "192.0.2.11"}]},
                      {"name": "Yard", "switches": [{"name": "two", "host": "192.0.2.12"}]}],
        })
        async def poll(sw):
            return {"ports": []}

        self.app = web.create_app(cfg, poll_fn=poll)
        self.admin = self.login("boss")
        self.store = store.Store(cfg.database)
        for name in ("audio", "video"):
            self.post(self.admin, f"/api/users/htpasswd/{name}", {"role": "viewer", "sites": ["hall"], "own_password": PASSWORD})
        self.audio = self.login("audio")
        self.video = self.login("video")

    def login(self, name):
        client = TestClient(self.app, headers=ORIGIN, client=("192.0.2.50", 1))
        if name == "boss":                       # the app starts once; the others only sign in
            client.__enter__()
            self.addCleanup(client.__exit__, None, None, None)
        self.assertEqual(client.post("/api/login", json={"username": name, "password": PASSWORD}).status_code, 200)
        return client

    def post(self, who, path, body=None, code=200):
        r = who.post(path, json=body or {})
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def items(self, who):
        return who.get("/api/intercom").json()["items"]

    def inbox(self, who):
        return who.get("/api/health").json()["inbox"]

    def test_acknowledge_and_delete(self):
        self.post(self.admin, "/api/intercom/announce", {"to": "all", "text": "maintenance"})
        note = self.items(self.audio)[0]
        self.assertEqual((note["new"], note["acked"], note["acks"]), (True, False, []))
        for _ in range(2):                                    # once per user
            note = self.post(self.audio, f"/api/intercom/{note['id']}/ack")["items"][0]
        self.assertEqual((note["new"], note["acked"], [a["by"] for a in note["acks"]]), (False, True, ["audio"]))
        other = self.items(self.video)[0]                     # another user does not see who else read it
        self.assertEqual((other["acked"], other["acks"]), (False, []))
        self.assertEqual([a["by"] for a in self.items(self.admin)[0]["acks"]], ["audio"])
        self.post(self.audio, f"/api/intercom/{note['id']}/delete", code=404)          # not the author
        self.post(self.admin, f"/api/intercom/{note['id']}/delete")
        self.assertEqual(self.items(self.video), [])
        self.post(self.audio, f"/api/intercom/{note['id']}/ack", code=404)

    def test_the_author_deletes_an_answered_request_and_nobody_acknowledges_what_they_cannot_see(self):
        self.ask("other")
        asked = self.items(self.audio)[0]
        self.post(self.video, f"/api/intercom/{asked['id']}/ack", code=404)
        self.post(self.video, f"/api/intercom/{asked['id']}/delete", code=404)
        self.post(self.admin, f"/api/intercom/{asked['id']}/answer", {"action": "deny", "answer": "no"})
        self.post(self.audio, f"/api/intercom/{asked['id']}/delete")
        self.assertEqual((self.items(self.audio), self.items(self.admin)), ([], []))

    def ask(self, topic="site", **more):
        return self.post(self.audio, "/api/intercom/requests", {"topic": topic, "text": "please", **more})

    def test_a_request_is_one_item_for_the_administrators_and_private_otherwise(self):
        self.ask()
        self.assertEqual(self.inbox(self.admin), 1)
        self.assertEqual(self.inbox(self.audio), 0)
        self.assertEqual(self.items(self.video), [])
        self.post(self.admin, "/api/intercom/read")
        self.assertEqual(self.inbox(self.admin), 1)          # stays until somebody answers

    def test_only_what_the_user_sees_can_be_named(self):
        self.ask(site="yard", switch_id="two")
        item = self.items(self.admin)[0]
        self.assertEqual((item["site"], item["switch_id"]), ("", ""))

    def test_approval_gives_the_site_at_once_and_tells_the_user(self):
        self.ask()
        number = self.items(self.admin)[0]["id"]
        body = {"give": {"sites": ["yard"]}, "answer": "there you go"}
        self.post(self.audio, f"/api/intercom/{number}/approve", body, 403)
        self.post(self.admin, f"/api/intercom/{number}/approve", body)
        self.assertEqual({s["id"] for s in self.audio.get("/api/sites").json()["sites"]}, {"hall", "yard"})
        self.assertEqual(self.inbox(self.audio), 1)
        item = self.items(self.audio)[0]
        self.assertEqual((item["status"], item["answer"], item["done"]), ("approved", "there you go", "sites: Yard"))
        self.post(self.audio, "/api/intercom/read")
        self.assertEqual(self.inbox(self.audio), 0)
        self.assertEqual(self.inbox(self.admin), 0)
        self.post(self.admin, f"/api/intercom/{number}/approve", body, 409)

    def test_a_failed_approval_leaves_the_request_open(self):
        self.ask()
        number = self.items(self.admin)[0]["id"]
        self.post(self.admin, f"/api/intercom/{number}/approve", {}, 422)
        self.assertEqual(self.items(self.admin)[0]["status"], "open")

    def test_work_is_accepted_and_later_done(self):
        self.ask("other")
        number = self.items(self.admin)[0]["id"]
        self.post(self.admin, f"/api/intercom/{number}/approve", {}, 422)
        self.post(self.admin, f"/api/intercom/{number}/answer", {"action": "accept"})
        self.store.messages_prune(time.time() + 10)
        self.assertEqual(self.items(self.audio)[0]["status"], "accepted")     # never expires while waiting
        self.post(self.admin, f"/api/intercom/{number}/answer", {"action": "done"})
        self.store.messages_prune(time.time() + 10)
        self.assertEqual(self.items(self.audio), [])

    def test_vlans_ports_features_and_rights(self):
        def approve(topic, give, code=200):
            self.ask(topic)
            number = next(m["id"] for m in self.items(self.admin) if m["status"] == "open")
            self.post(self.admin, f"/api/intercom/{number}/approve", {"give": give}, code)
            if code != 200:
                self.post(self.admin, f"/api/intercom/{number}/answer", {"action": "deny"})

        approve("vlan", {"vlans": "15"}, 409)                  # sees all VLANs already
        self.store.vlan_limit_set("htpasswd", "audio", "11")
        approve("vlan", {"vlans": "15"})
        self.assertEqual(self.store.vlan_limit_of("htpasswd", "audio"), "11, 15")
        approve("ports", {"switch_id": "one", "ports": "3"}, 409)    # not restricted: nothing to add
        self.store.port_limit_set("one", "htpasswd", "audio", False, "1-2", "11")
        approve("ports", {"switch_id": "one", "ports": "3", "vlans": "15"})
        row = self.store.port_limits_all()[0]
        self.assertEqual((row["ports"], row["vlans"]), ("1-2, 3", "11, 15"))
        approve("feature", {"features": ["vendors", "nonsense"]})
        self.assertEqual(self.audio.get("/api/me").json()["features"], ["vendors"])
        self.post(self.admin, "/api/roles", {"name": "patcher", "rights": ["switches"]})
        approve("right", {"role": "patcher", "sites": ["hall"]})
        self.assertEqual(self.store.grants_of("htpasswd", "audio", []), [(["switches"], "hall")])

    def test_announcements_reach_those_meant(self):
        self.post(self.admin, "/api/intercom/announce", {"to": "site", "name": "yard", "text": "yard only"})
        self.post(self.admin, "/api/intercom/announce", {"to": "user", "name": "htpasswd:video", "text": "for video"})
        self.post(self.admin, "/api/intercom/announce", {"to": "all", "text": "everyone"})
        self.post(self.admin, "/api/intercom/announce", {"to": "user", "name": "htpasswd:nobody", "text": "x"}, 422)
        self.assertEqual([m["text"] for m in self.items(self.audio)], ["everyone"])
        self.assertEqual([m["text"] for m in self.items(self.video)], ["everyone", "for video"])
        self.post(self.audio, "/api/intercom/announce", {"to": "all", "text": "x"}, 403)
        number = self.items(self.audio)[0]["id"]
        self.post(self.audio, f"/api/intercom/{number}/delete", code=404)

    def test_system_messages_only_when_wanted_and_only_for_own_sites(self):
        snapshot = {"ports": [], "health": {"problems": []}}
        for switch in ("one", "two"):
            self.store.save_ok(switch, time.time(), snapshot)
            self.store.save_error(switch, time.time(), "timeout")
            self.store.save_error(switch, time.time(), "timeout")
            self.store.save_ok(switch, time.time(), {"ports": [], "health": {"problems": ["fan 1 failed"]}})
        self.assertEqual(self.items(self.audio), [])
        self.post(self.audio, "/api/intercom/prefs", {"system": True})
        found = self.items(self.audio)
        self.assertEqual(sorted(m["topic"] for m in found), ["hardware", "offline", "online"])
        self.assertEqual({m["switch_name"] for m in found}, {"one"})

    def test_withdraw_limits_and_retention(self):
        for _ in range(20):
            self.ask()
        self.post(self.audio, "/api/intercom/requests", {"topic": "site", "text": "more"}, 429)
        number = self.items(self.audio)[0]["id"]
        self.post(self.video, f"/api/intercom/{number}/delete", code=404)
        self.post(self.audio, f"/api/intercom/{number}/delete")
        self.assertEqual(len(self.items(self.admin)), 19)
        self.post(self.audio, "/api/intercom/requests", {"topic": "site", "text": "again"}, 429)      # withdrawn ones count
        keep = {"message_days": 10, "journal_days": 100, "history_days": 30, "own_password": PASSWORD}
        self.post(self.audio, "/api/retention", keep, 403)
        self.assertEqual(self.post(self.admin, "/api/retention", keep)["history_days"], 30)
        self.assertEqual(self.store.history_days(), 30)


if __name__ == "__main__":
    unittest.main()
