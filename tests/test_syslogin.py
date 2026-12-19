import asyncio
import json
import socket
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from switch_overview import baseline, syslogin


class ReceiverTest(unittest.TestCase):
    def test_only_switches_and_only_for_a_while(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SimpleNamespace(database=str(Path(tmp) / "o.db"))
            r = syslogin.Receiver({}, cfg)
            r.sources = {"192.0.2.11": "one"}
            r.datagram_received(b"<14>port 1 up\x1b[31m", ("192.0.2.11", 1))
            r.datagram_received(b"not a switch", ("192.0.2.99", 1))
            self.assertEqual((r.received, r.rejected), (1, 1))
            self.assertNotIn("\x1b", r.lines("one")[0][1])
            asyncio.run(r.flush())
            self.assertEqual(len(r.lines("one")), 1)
            r.waiting = [(time.time() - 3 * 3600, "one", "old")]
            asyncio.run(r.flush())
            self.assertEqual(len(r.lines("one")), 1, "older than two hours is gone")
            for _ in range(syslogin.PER_SOURCE_S * 3):
                r.datagram_received(b"flood", ("192.0.2.11", 1))
            self.assertLessEqual(len(r.waiting), syslogin.PER_SOURCE_S * 2)

    def test_it_listens_only_while_switched_on(self):
        async def run():
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            settings = {baseline.RECEIVER: json.dumps({"enabled": True, "port": port, "hours": 2})}
            cfg = SimpleNamespace(database=str(Path(tmp) / "o.db"), demo=False,
                                  all_switches=lambda: [SimpleNamespace(id="one", host="127.0.0.1")])
            r = syslogin.Receiver({"store": SimpleNamespace(settings_get=lambda: settings)}, cfg)
            await r.apply()
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                sender.sendto(b"link up", ("127.0.0.1", port))
            await asyncio.sleep(0.2)
            self.assertEqual(r.received, 1)
            settings[baseline.RECEIVER] = ""
            await r.apply()
            self.assertIsNone(r.transport)
            self.assertEqual(r.lines("one")[0][1], "link up", "kept on disk when switched off")

        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
