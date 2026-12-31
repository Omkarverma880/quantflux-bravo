"""The public IPv4 address(es) this server calls out from, for Zerodha's IP whitelist."""
from __future__ import annotations

import ipaddress
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx

SERVICES = ("https://api.ipify.org", "https://checkip.amazonaws.com", "https://ipv4.icanhazip.com")
CACHE_S = 60        # the address needs no sign-in, so repeated calls must not hammer the services

_lock = threading.Lock()
_cached: tuple[float, dict] | None = None


def _ask(url: str) -> str | None:
    try:
        return str(ipaddress.IPv4Address(httpx.get(url, timeout=4).raise_for_status().text.strip()))
    except (httpx.HTTPError, ValueError):
        return None


def lookup() -> dict | None:
    """Asks every service, so a server that uses more than one address shows them all. None if none answered."""
    global _cached
    with _lock:
        if _cached and time.monotonic() - _cached[0] < CACHE_S:
            return _cached[1]
        with ThreadPoolExecutor(len(SERVICES)) as pool:
            ips = sorted({ip for ip in pool.map(_ask, SERVICES) if ip})
        if not ips:
            return None
        out = {"outbound_ip": ips[0], "outbound_ips": ips,
               "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _cached = (time.monotonic(), out)
        return out
