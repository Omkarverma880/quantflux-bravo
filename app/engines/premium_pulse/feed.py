"""
Live premiums: Zerodha's WebSocket first, its quote API for whatever the socket has not
refreshed. Callers get the time a price was received and the time it was traded, and decide
themselves whether that is fresh enough to act on.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from app.engines import indices as IX

logger = logging.getLogger("premium_pulse.feed")

TICK_FRESH_S = 5
REST_EVERY_S = 2.0
RECONNECT_AFTER_S = 30

_start_lock = threading.Lock()


@dataclass
class Price:
    ltp: float
    bid: Optional[float]
    ask: Optional[float]
    received: datetime
    traded: Optional[datetime]

    def fresh(self, now: datetime, max_age_s: float = 10) -> bool:
        """Received just now, and a trade of this session, not yesterday's close."""
        return ((now - self.received).total_seconds() <= max_age_s
                and self.traded is not None and self.traded.date() == now.date())

    def traded_within(self, now: datetime, seconds: float) -> bool:
        return self.traded is not None and (now - self.traded).total_seconds() <= seconds


def _naive(value) -> Optional[datetime]:
    if isinstance(value, str) and value:
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    return value.replace(tzinfo=None) if isinstance(value, datetime) else None


def parse(raw: dict, now: datetime) -> Optional[Price]:
    ltp = float(raw.get("last_price") or 0)
    if ltp <= 0:
        return None
    depth = raw.get("depth") or {}

    def best(side):
        return next((float(x["price"]) for x in depth.get(side) or [] if float(x.get("price") or 0) > 0), None)
    return Price(ltp, best("buy"), best("sell"), now, _naive(raw.get("last_trade_time")))


class Socket:
    """One KiteTicker. It reconnects by itself; when it gives up, Feed starts a new one."""

    def __init__(self, key: tuple[str, str]):
        from kiteconnect import KiteTicker
        self.key, self.tokens, self.prices = key, set(), {}
        self.state, self.changed_at = "connecting", time.monotonic()
        t = self.ticker = KiteTicker(key[0], key[1], reconnect_max_tries=300, reconnect_max_delay=15)
        t.on_ticks, t.on_connect, t.on_close = self._ticks, self._connected, self._closed
        t.on_error = lambda ws, code, reason: None      # the default handler logs the URL, which holds the token
        t.on_reconnect = lambda ws, n: self._set("reconnecting")
        t.on_noreconnect = lambda ws: self._set("dead")
        self._run(lambda: t.connect(threaded=True))

    @staticmethod
    def _run(fn) -> None:
        """Twisted may only be used from its own thread once it is running."""
        from twisted.internet import reactor
        with _start_lock:
            if reactor.running:
                reactor.callFromThread(fn)
                return
            fn()
            for _ in range(50):
                if reactor.running:
                    return
                time.sleep(0.02)

    def _set(self, state: str) -> None:
        if state != self.state:
            logger.info("price socket %s", state)
        self.state, self.changed_at = state, time.monotonic()

    def _connected(self, ws, _response) -> None:
        self._set("connected")
        self._subscribe(list(self.tokens))

    def _closed(self, ws, code, reason) -> None:
        if self.state != "dead":
            self._set("reconnecting")

    def _ticks(self, ws, ticks) -> None:
        now = IX.now_ist()
        for t in ticks:
            price = parse(t, now)
            if price:
                self.prices[t["instrument_token"]] = price

    def _subscribe(self, tokens: list[int]) -> None:
        if tokens:
            self.ticker.subscribe(tokens)
            self.ticker.set_mode(self.ticker.MODE_FULL, tokens)

    def want(self, tokens: set[int]) -> None:
        new, old = tokens - self.tokens, self.tokens - tokens
        self.tokens = set(tokens)
        for token in old:
            self.prices.pop(token, None)
        if self.state == "connected" and new:
            self._run(lambda: self._subscribe(list(new)))
        if self.state == "connected" and old:
            self._run(lambda: self.ticker.unsubscribe(list(old)))

    def close(self) -> None:
        self._run(self.ticker.close)


class Feed:
    def __init__(self):
        self.socket: Optional[Socket] = None
        self.prices: dict[int, Price] = {}
        self._rest_at = 0.0
        self.error: Optional[str] = None

    def state(self) -> str:
        return self.socket.state if self.socket else "off"

    def _ensure_socket(self, broker, tokens: set[int]) -> None:
        key = (getattr(broker.kite, "api_key", None), getattr(broker.kite, "access_token", None))
        if not all(key):
            return
        s = self.socket
        if s and (s.key != key or (s.state != "connected"
                                   and time.monotonic() - s.changed_at > RECONNECT_AFTER_S * (1 + (s.state != "dead")))):
            s.close()
            s = self.socket = None
        if s is None:
            s = self.socket = Socket(key)
        s.want(tokens)

    def read(self, broker, wanted: dict[int, str]) -> dict[int, Price]:
        """``wanted`` maps instrument token to 'NFO:SYMBOL'."""
        self.prices = {k: v for k, v in self.prices.items() if k in wanted}
        if not wanted:
            return self.prices
        now = IX.now_ist()
        try:
            self._ensure_socket(broker, set(wanted))
        except Exception as exc:
            logger.warning("price socket failed: %s", type(exc).__name__)
        if self.socket:
            self.prices.update({k: v for k, v in self.socket.prices.items() if k in wanted})
        max_age = TICK_FRESH_S if self.state() == "connected" else REST_EVERY_S
        old = [k for k in wanted if k not in self.prices
               or (now - self.prices[k].received).total_seconds() >= max_age]
        if old and time.monotonic() - self._rest_at >= REST_EVERY_S:
            self._rest_at = time.monotonic()
            try:
                quotes = broker.get_quote([wanted[k] for k in old]) or {}
                self.error = None
                for k in old:
                    price = parse(quotes.get(wanted[k]) or {}, now)
                    if price:
                        self.prices[k] = price
            except Exception as exc:
                self.error = type(exc).__name__
                logger.warning("quotes failed: %s", type(exc).__name__)
        return self.prices
