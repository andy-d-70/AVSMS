"""A and PTR lookups with the server's resolver, with a time limit.

Answers are untrusted text. Only the A lookup decides which address is used, and that
address is then checked against discovery.networks.
"""
from __future__ import annotations

import asyncio
import socket

TIMEOUT_S = 4


async def resolve(name: str) -> list[str]:
    """IPv4 addresses (A records / hosts file); [] if the name does not resolve."""
    try:
        found = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
            name, None, family=socket.AF_INET, type=socket.SOCK_DGRAM), TIMEOUT_S)
    except (OSError, UnicodeError, TimeoutError):
        return []
    return list(dict.fromkeys(info[4][0] for info in found))


async def reverse(address: str) -> str:
    """Name from the PTR record; "" if there is none."""
    try:
        name, _port = await asyncio.wait_for(asyncio.get_running_loop().getnameinfo(
            (address, 0), socket.NI_NAMEREQD), TIMEOUT_S)
    except (OSError, UnicodeError, TimeoutError):
        return ""
    return name
