"""A second event loop in its own thread for SNMP work.

Decoding SNMP answers in pysnmp is CPU work. On the web server's loop it delays every
request while switches are polled; here the web loop keeps its turn. All SNMP calls of
the web app must go through this one loop, because pysnmp engines belong to a loop.
"""
from __future__ import annotations

import asyncio
import sys
import threading
from typing import Any, Awaitable, Callable


class Worker:
    def __init__(self) -> None:
        # Windows' default loop reports a refused UDP datagram as a failed socket; SNMP runs on the plain one
        self.loop = asyncio.SelectorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="snmp", daemon=True)
        self.thread.start()

    def wrap(self, fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        """fn runs on the worker loop; cancelling the caller (timeouts) cancels it there."""
        async def call(*args: Any) -> Any:
            return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(fn(*args), self.loop))
        return call

    def stop(self) -> None:
        async def cancel_all() -> None:
            tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        asyncio.run_coroutine_threadsafe(cancel_all(), self.loop).result(timeout=10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=10)
        if not self.thread.is_alive():
            self.loop.close()
