"""
Zerodha broker wrapper for Account B.

STUB. Fill in once you have:
  - Account B's Kite API key + secret
  - A Zerodha login flow (same OAuth dance QuantFlux uses)
  - Persisted access token storage

Keep this file as the ONLY place that imports `kiteconnect` — engines must
never touch the SDK directly. That way paper mode, live/paper gating and
mocking for tests all live in one place.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from app import config

logger = logging.getLogger("broker")


@dataclass
class OrderIntent:
    symbol: str
    exchange: str
    side: str            # "BUY" or "SELL"
    quantity: int
    order_type: str = "MARKET"
    product: str = "MIS"
    tag: Optional[str] = None


class Broker:
    """One instance per process, created at startup. Thread-safe for reads.

    `place_order` honours the two global gates (``PAPER_TRADE`` and
    ``TRADING_ENABLED``). If either forbids live trading, it logs the paper
    fill and returns a fake order id. The engines never see the difference.
    """

    def __init__(self) -> None:
        self._kite = None  # lazy — KiteConnect import only when we actually need it
        self._access_token: Optional[str] = None

    # ── connection lifecycle ───────────────────────────────────────────────
    def is_connected(self) -> bool:
        return self._access_token is not None

    def connect(self, access_token: str) -> None:
        """Called after the OAuth callback hands us a fresh access token."""
        from kiteconnect import KiteConnect  # local import keeps boot time low
        if not config.KITE_API_KEY:
            raise RuntimeError("KITE_API_KEY (Account B) not configured")
        self._kite = KiteConnect(api_key=config.KITE_API_KEY)
        self._kite.set_access_token(access_token)
        self._access_token = access_token
        logger.info("Broker connected for Account B")

    def disconnect(self) -> None:
        self._kite = None
        self._access_token = None

    # ── reads ──────────────────────────────────────────────────────────────
    def ltp(self, symbol: str, exchange: str = "NSE") -> Optional[float]:
        if not self.is_connected():
            return None
        try:
            q = self._kite.ltp([f"{exchange}:{symbol}"])
            return float(q[f"{exchange}:{symbol}"]["last_price"])
        except Exception as exc:
            logger.warning("ltp(%s) failed: %s", symbol, exc)
            return None

    # ── writes ─────────────────────────────────────────────────────────────
    def _live_allowed(self) -> bool:
        return (config.TRADING_ENABLED and not config.PAPER_TRADE and self.is_connected())

    def place_order(self, intent: OrderIntent) -> dict:
        """Entry point for every engine. Returns a dict with order_id and mode."""
        if not self._live_allowed():
            logger.info("PAPER fill: %s", intent)
            return {"order_id": f"PAPER-{intent.symbol}-{id(intent)}",
                    "mode": "paper", "intent": intent.__dict__}

        try:
            oid = self._kite.place_order(
                variety="regular",
                exchange=intent.exchange,
                tradingsymbol=intent.symbol,
                transaction_type=intent.side,
                quantity=int(intent.quantity),
                order_type=intent.order_type,
                product=intent.product,
                tag=intent.tag or "bravo",
            )
            return {"order_id": oid, "mode": "live", "intent": intent.__dict__}
        except Exception as exc:
            logger.error("place_order failed: %s | %s", intent, exc)
            return {"order_id": None, "mode": "live", "error": str(exc),
                    "intent": intent.__dict__}


# Module-level singleton. Engines import this.
BROKER = Broker()
