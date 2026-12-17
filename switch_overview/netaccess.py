"""Client address handling: trusted reverse proxies and the client allowlist.

- The real client IP is taken from X-Forwarded-For only when the direct peer is a
  trusted proxy (rightmost address that is not itself a trusted proxy).
- The allowlist always exists; empty means nobody may use the web interface.
"""
from __future__ import annotations

import ipaddress
import socket
import time
from typing import Iterable

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_networks(values: Iterable[str], what: str) -> list[Network]:
    nets = []
    for v in values:
        try:
            nets.append(ipaddress.ip_network(str(v).strip(), strict=False))
        except ValueError:
            raise ValueError(f"{what}: '{v}' is not an IP address or network") from None
    return nets


def _ip(value: str | None):
    if not value:
        return None
    value = value.strip()
    if value.startswith("[") and "]" in value:      # [IPv6]:port
        value = value[1:value.index("]")]
    elif value.count(":") == 1:                    # IPv4:port
        value = value.split(":", 1)[0]
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return ip.ipv4_mapped                       # ::ffff:192.0.2.1 -> 192.0.2.1
    return ip


def _in(ip, nets: list[Network]) -> bool:
    return ip is not None and any(ip.version == n.version and ip in n for n in nets)


def client_ip(peer: str | None, forwarded_for: str | None, trusted: list[Network]):
    """Returns the client's ipaddress object, or None if it cannot be determined."""
    ip = _ip(peer)
    if ip is None or not forwarded_for or not _in(ip, trusted):
        return ip
    hops = [h for h in (x.strip() for x in forwarded_for.split(",")) if h]
    for hop in reversed(hops):
        hop_ip = _ip(hop)
        if hop_ip is None:
            return None                     # malformed header from behind the proxy
        if not _in(hop_ip, trusted):
            return hop_ip
        ip = hop_ip
    return ip                               # all hops are trusted proxies


def allowed(ip, allowlist: list[Network]) -> bool:
    return _in(ip, allowlist)


def parse_ip(value: str | None):
    """Parse a client IP string (may include port or be IPv6-mapped) to an address object."""
    return _ip(value)


class LogThrottle:
    """Allows one log line per key per interval; bounded memory."""

    def __init__(self, interval_s: float = 600, max_keys: int = 5000):
        self.interval_s, self.max_keys = interval_s, max_keys
        self._last: dict[str, float] = {}

    def should_log(self, key: str, now: float | None = None) -> bool:
        now = now or time.time()
        if now - self._last.get(key, 0) < self.interval_s:
            return False
        if len(self._last) >= self.max_keys:
            self._last.clear()
        self._last[key] = now
        return True


def ensure_public(host: str) -> None:
    """Raises ValueError unless every address of the host is a public one: no loopback, private, link-local or
    reserved address. For addresses the server is asked to call (webhooks), so it cannot be used to reach inside."""
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except (socket.gaierror, UnicodeError, OSError):
        raise ValueError(f"{host} cannot be resolved") from None
    for address in found:
        ip = _ip(address)
        if ip is None or not ip.is_global:
            raise ValueError(f"{host} is not a public address (internal addresses are refused)")
