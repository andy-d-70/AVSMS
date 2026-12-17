"""The kept SNMPv3 session of the write user: opened once, dropped on an error or another login (python -m unittest -v)."""
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from pysnmp.proto.api import v2c

from switch_overview import writes

SW = SimpleNamespace(id="one", host="192.0.2.11", snmp=SimpleNamespace(port=161))
CREDS = {"user": "writer", "auth": "SHA512", "priv": "AES", "auth_key": "aaaaaaaa", "priv_key": "bbbbbbbb"}
OIDS = ["1.3.6.1.4.1.4526.10.43.1.20.1.1.0", "1.3.6.1.4.1.4526.10.43.1.20.1.2.0", "1.3.6.1.4.1.4526.10.43.1.20.1.3.0"]


class FakeLink:
    made, calls, fail_new = 0, [], False

    def __init__(self, sw, creds):
        FakeLink.made += 1
        self.finger, self.lock, self.used, self.closed, self.fail = writes._finger(sw, creds), asyncio.Lock(), time.monotonic(), False, FakeLink.fail_new

    async def open(self):
        pass

    async def ask(self, command, *binds):
        FakeLink.calls.append(command.__name__)
        if self.fail:
            raise ConnectionError("no answer")
        return [] if command.__name__ == "set_cmd" else [(None, v2c.Integer(1))] * len(binds)

    def close(self):
        self.closed = True


class SessionTest(unittest.TestCase):
    def setUp(self):
        FakeLink.made, FakeLink.calls = 0, []
        patcher = mock.patch.object(writes, "_Link", FakeLink)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_async(self, coro):
        async def wrapped():
            try:
                return await coro
            finally:
                if writes._reaper:
                    writes._reaper.cancel()
                writes._reaper = None
                writes._links.clear()
        return asyncio.run(wrapped())

    def test_one_session_for_many_requests(self):
        async def go():
            await writes._exchange(SW, CREDS, OIDS, [0, 0, 0])
            await writes._exchange(SW, CREDS, OIDS, [1, 1, 1])
            await writes._exchange(SW, CREDS, OIDS, None)
        self.run_async(go())
        self.assertEqual(FakeLink.made, 1)

    def test_a_blink_step_does_not_read_back(self):
        self.run_async(writes._exchange(SW, CREDS, OIDS, [0, 0, 0], verify=False))
        self.assertEqual(FakeLink.calls, ["set_cmd"])
        FakeLink.calls.clear()
        self.run_async(writes._exchange(SW, CREDS, OIDS, [0, 0, 0]))
        self.assertEqual(FakeLink.calls, ["set_cmd", "get_cmd"])

    def test_a_stale_session_is_replaced_and_the_request_repeated(self):
        async def go():
            await writes._exchange(SW, CREDS, OIDS, None)
            first = writes._links["one"]
            first.fail = True                                   # the switch restarted: this session is no good any more
            self.assertEqual(await writes._exchange(SW, CREDS, OIDS, [1, 1, 1]), [1, 1, 1])
            self.assertTrue(first.closed)
            self.assertIsNot(writes._links["one"], first)
        self.run_async(go())
        self.assertEqual(FakeLink.made, 2)

    def test_a_new_session_that_fails_is_not_tried_twice(self):
        FakeLink.fail_new = True
        self.addCleanup(setattr, FakeLink, "fail_new", False)

        async def go():
            with self.assertRaises(ConnectionError):
                await writes._exchange(SW, CREDS, OIDS, None)
            self.assertNotIn("one", writes._links)
        self.run_async(go())
        self.assertEqual(FakeLink.made, 1)

    def test_other_credentials_or_address_make_a_new_session(self):
        async def go():
            await writes._exchange(SW, CREDS, OIDS, None)
            old = writes._links["one"]
            await writes._exchange(SW, {**CREDS, "priv_key": "cccccccc"}, OIDS, None)
            self.assertTrue(old.closed)
            await writes._exchange(SimpleNamespace(id="one", host="192.0.2.99", snmp=SW.snmp), {**CREDS, "priv_key": "cccccccc"}, OIDS, None)
        self.run_async(go())
        self.assertEqual(FakeLink.made, 3)

    def test_an_idle_session_is_closed(self):
        async def go():
            await writes._exchange(SW, CREDS, OIDS, None)
            link = writes._links["one"]
            writes._reap()
            self.assertIn("one", writes._links)             # in use a moment ago
            link.used -= writes.IDLE_S + 1
            writes._reap()
            self.assertNotIn("one", writes._links)
            self.assertTrue(link.closed)
        self.run_async(go())

    def test_there_are_not_too_many(self):
        async def go():
            for n in range(writes.MAX_LINKS + 3):
                await writes._exchange(SimpleNamespace(id=f"s{n}", host="192.0.2.11", snmp=SW.snmp), CREDS, OIDS, None)
            self.assertEqual(len(writes._links), writes.MAX_LINKS)
        self.run_async(go())

    def test_a_credential_never_appears_in_the_fingerprint(self):
        self.assertNotIn("aaaaaaaa", repr(writes._finger(SW, CREDS)))


class WarmTest(unittest.TestCase):
    def test_warming_up_is_done_once_a_minute_and_never_raises(self):
        async def go():
            called = []

            async def warm_io(sw, creds):
                called.append(sw.id)
                if len(called) == 2:
                    raise ConnectionError("no answer")

            async def ready(sid):
                return SW, CREDS

            cycler = writes.Cycler({}, SimpleNamespace(), None, None, None, warm_io)
            cycler.ready = ready
            cycler.warm("one")
            cycler.warm("one")                                  # within a minute: nothing
            await asyncio.sleep(0.05)
            self.assertEqual(called, ["one"])
            cycler.warmed["one"] -= writes.WARM_EVERY_S + 1
            cycler.warm("one")                                  # this one fails: nobody notices
            await asyncio.sleep(0.05)
            self.assertEqual(called, ["one", "one"])
            cycler.busy.add("one")
            cycler.warmed["one"] -= writes.WARM_EVERY_S + 1
            cycler.warm("one")                                  # a job is running on the switch
            await asyncio.sleep(0.05)
            self.assertEqual(len(called), 2)
        asyncio.run(go())

    def test_without_a_warm_function_nothing_happens(self):
        async def go():
            cycler = writes.Cycler({}, SimpleNamespace(), None)
            cycler.warm("one")
            self.assertEqual(cycler.warmed, {})
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
