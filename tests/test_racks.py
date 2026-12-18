"""Inventory > Racks: administrators define racks, switches get a place in them; nothing overlaps, nothing leaves the rack."""
import asyncio
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

import httpx

from switch_overview import auth, config, demo
from switch_overview.store import Store
from switch_overview.web import create_app

PW = "correct horse battery"


class RackTest(unittest.TestCase):
    def run_app(self, check):
        async def main():
            with tempfile.TemporaryDirectory() as tmp:
                htp = os.path.join(tmp, "htpasswd")
                for name in ("alice", "viewer"):
                    auth.set_htpasswd_user(htp, name, PW, rounds=4)
                cfg = config.parse({
                    "demo": True, "database": os.path.join(tmp, "t.db"), "admins": ["alice"],
                    "web": {"secure_cookies": False, "allowed_clients": ["192.0.2.0/24"]},
                    "auth": {"htpasswd": htp, "otp": "off"},
                    "sites": [{"name": "Hall", "switches": [{"name": "H1", "host": "192.0.2.1"}, {"name": "H2", "host": "192.0.2.2"}]}]})
                app = create_app(cfg, poll_fn=demo.poll_switch)
                async with app.router.lifespan_context(app):
                    def client():
                        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("192.0.2.10", 5)), base_url="http://testserver")
                    async with client() as admin, client() as viewer:
                        for c, name in ((admin, "alice"), (viewer, "viewer")):
                            self.assertEqual((await c.post("/api/login", json={"username": name, "password": PW})).status_code, 200)
                        await check(admin, viewer)
        asyncio.run(main())

    def test_other_devices_batch_and_resize(self):
        async def check(admin, viewer):
            rid = (await admin.post("/api/racks", json={"name": "A1", "height": 12})).json()["id"]
            layout = lambda *items, c=admin: c.post(f"/api/racks/{rid}/layout", json={"items": list(items)})
            rack = lambda: admin.get("/api/racks")
            server = {"name": "srv", "kind": "server", "position": 10, "units": 2}
            self.assertEqual((await layout(server, c=viewer)).status_code, 403)
            # all or nothing: the second one collides, so the first is not saved either
            bad = await layout({"switch_id": "h1", "position": 1}, server, {"name": "fw", "position": 11})
            self.assertEqual(bad.status_code, 422)
            self.assertIn("fw", bad.json()["detail"])
            self.assertEqual((await rack()).json()["racks"][0]["devices"], [])
            self.assertEqual((await layout({"switch_id": "h1", "position": 1}, server)).status_code, 200)
            self.assertEqual((await admin.post("/api/switches/h2/rack", json={"rack_id": rid, "position": 11})).status_code, 422)
            other = (await rack()).json()["racks"][0]["devices"][0]
            self.assertEqual((other["name"], other["kind"], other["position"], other["other"]), ("srv", "server", 10, True))
            # smaller: refused while something sticks out, fine when it moves in the same step
            smaller = {"name": "A1", "height": 8}
            self.assertEqual((await admin.put(f"/api/racks/{rid}", json=smaller)).status_code, 422)
            self.assertEqual((await rack()).json()["racks"][0]["height"], 12)
            move = {"device_id": other["id"], "position": 5, "units": 2}
            self.assertEqual((await admin.put(f"/api/racks/{rid}", json={**smaller, "items": [move]})).status_code, 200)
            now = (await rack()).json()["racks"][0]
            self.assertEqual((now["height"], now["devices"][0]["name"], now["devices"][0]["position"]), (8, "srv", 5))
            self.assertEqual((await layout({"device_id": "nope", "position": 1})).status_code, 404)
            self.assertEqual((await layout({"device_id": other["id"], "remove": True}, {"switch_id": "h1", "remove": True})).status_code, 200)
            self.assertEqual((await rack()).json()["racks"][0]["devices"], [])
        self.run_app(check)

    def test_define_place_and_see(self):
        async def check(admin, viewer):
            self.assertEqual((await viewer.post("/api/racks", json={"name": "A1"})).status_code, 403)
            made = await admin.post("/api/racks", json={"name": "A1", "location": "Room 2", "height": 12})
            self.assertEqual(made.status_code, 200)
            rid = made.json()["id"]
            self.assertEqual((await admin.post("/api/racks", json={"name": "a1"})).status_code, 409)           # names are unique
            self.assertEqual((await admin.post("/api/racks", json={"name": "B", "height": 99})).status_code, 422)
            self.assertEqual((await admin.post("/api/racks", json={"name": "B", "site_id": "nowhere"})).status_code, 422)
            place = lambda sid, **kw: admin.post(f"/api/switches/{sid}/rack", json={"rack_id": rid, **kw})
            self.assertEqual((await place("h1", position=3, units=2)).status_code, 200)
            self.assertEqual((await place("h2", position=4, units=1)).status_code, 422)                         # overlaps unit 3-4
            self.assertEqual((await place("h2", position=12, units=2)).status_code, 422)                        # sticks out at the top
            self.assertEqual((await place("h2", position=5)).status_code, 200)
            self.assertEqual((await place("h1", position=3, units=2)).status_code, 200)                         # itself is no obstacle
            got = (await admin.get("/api/racks")).json()["racks"][0]
            self.assertEqual([(d["id"], d["position"], d["units"]) for d in got["devices"]], [("h2", 5, 1), ("h1", 3, 2)])   # top down
            self.assertEqual((await admin.put(f"/api/racks/{rid}", json={"name": "A1", "height": 4})).status_code, 422)   # a device above
            self.assertEqual((await admin.put(f"/api/racks/{rid}", json={"name": "Rack A", "height": 12})).status_code, 200)
            tile = [s for s in (await admin.get("/api/sites")).json()["sites"][0]["switches"] if s["id"] == "h1"][0]
            self.assertEqual(tile["rack"], "Rack A")                                                            # the label follows the name
            self.assertEqual((await admin.delete(f"/api/racks/{rid}")).status_code, 200)
            self.assertEqual((await admin.get("/api/racks")).json()["racks"], [])
            self.assertEqual((await admin.delete(f"/api/racks/{rid}")).status_code, 404)
        self.run_app(check)

    def test_the_old_label_still_works(self):
        async def check(admin, viewer):
            self.assertEqual((await admin.post("/api/switches/h1/rack", json={"rack": "R7"})).status_code, 200)
            self.assertEqual((await admin.post("/api/switches/h2/rack", json={"rack": "r7"})).status_code, 200)   # the same rack
            racks = (await admin.get("/api/racks")).json()["racks"]
            self.assertEqual([(r["name"], len(r["devices"])) for r in racks], [("R7", 2)])
            self.assertEqual((await admin.post("/api/switches/h1/rack", json={"rack": ""})).status_code, 200)
            self.assertEqual(len((await admin.get("/api/racks")).json()["racks"][0]["devices"]), 1)
        self.run_app(check)


class MigrationTest(unittest.TestCase):
    def test_labels_of_before_become_racks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "db")
            Store(path)
            db = sqlite3.connect(path)
            db.executescript("DROP TABLE switch_racks; DROP TABLE racks; CREATE TABLE switch_racks (switch_id TEXT PRIMARY KEY, rack TEXT NOT NULL);"
                             "INSERT INTO switch_racks VALUES ('a', 'R1'), ('b', 'R1'), ('c', 'R2');")
            db.commit()
            db.close()
            store = Store(path)
            self.assertEqual([r["name"] for r in store.racks_all()], ["R1", "R2"])
            self.assertEqual(store.racks(), {"a": "R1", "b": "R1", "c": "R2"})
            self.assertEqual(len({p["rack_id"] for p in store.rack_places().values()}), 2)


if __name__ == "__main__":
    unittest.main()
