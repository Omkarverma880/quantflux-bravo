"""
Zerodha access for the engines, one Broker per user.

Same interface and order handling as QuantFlux's core/broker.py. Two differences,
both about never selling twice:
  * a derivatives SELL is refused beyond what is held and not already being sold
  * GTT read/cancel failures are raised instead of reported as "no GTTs", which
    the engine would answer by placing a second one
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import date
from enum import Enum

from app import config, zerodha_auth

logger = logging.getLogger("broker")

TICK = 0.05
_instruments: dict[str, tuple[date, list[dict]]] = {}
_instruments_lock = threading.Lock()


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


class ProductType(str, Enum):
    MIS = "MIS"
    NRML = "NRML"


class Exchange(str, Enum):
    NFO = "NFO"
    BFO = "BFO"


@dataclass
class OrderRequest:
    tradingsymbol: str
    exchange: Exchange
    side: OrderSide
    quantity: int
    order_type: OrderType = OrderType.MARKET
    product: ProductType = ProductType.MIS
    price: float = 0.0
    tag: str = ""


@dataclass
class OrderResponse:
    order_id: str


@dataclass
class Position:
    tradingsymbol: str
    exchange: str
    quantity: int
    average_price: float
    pnl: float
    product: str
    last_price: float


class Broker:
    def __init__(self, kite):
        self.kite = kite

    # ── orders ──
    def place_order(self, req: OrderRequest) -> OrderResponse:
        if config.PAPER_TRADE or not config.TRADING_ENABLED:
            raise RuntimeError("live orders are off (PAPER_TRADE / TRADING_ENABLED)")
        if req.side == OrderSide.SELL:
            self._assert_held(req)
        order_type, price = req.order_type, req.price
        if order_type == OrderType.MARKET:
            # Zerodha rejects plain MARKET orders over the API: send a LIMIT 5% through the price.
            instrument = f"{req.exchange.value}:{req.tradingsymbol}"
            ltp = self.kite.ltp([instrument])[instrument]["last_price"]
            steps = round((ltp * 1.05 if req.side == OrderSide.BUY else ltp * 0.95) / TICK, 6)
            steps = -(-steps // 1) if req.side == OrderSide.BUY else steps // 1
            order_type, price = OrderType.LIMIT, max(TICK, round(steps * TICK, 2))
        logger.warning("LIVE ORDER: %s %s x %s @ %s %s", req.side.value, req.quantity,
                       req.tradingsymbol, order_type.value, price)
        order_id = self.kite.place_order(
            variety=self.kite.VARIETY_REGULAR, exchange=req.exchange.value,
            tradingsymbol=req.tradingsymbol, transaction_type=req.side.value,
            quantity=req.quantity, product=req.product.value, order_type=order_type.value,
            price=price, tag=req.tag[:20] or None)
        return OrderResponse(order_id=str(order_id))

    def _assert_held(self, req: OrderRequest) -> None:
        held = sum(p.quantity for p in self.get_positions("net") if p.tradingsymbol == req.tradingsymbol)
        selling = sum(o["quantity"] - (o.get("filled_quantity") or 0) for o in self.get_orders()
                      if o["tradingsymbol"] == req.tradingsymbol and o["transaction_type"] == "SELL"
                      and o["status"] not in ("COMPLETE", "REJECTED", "CANCELLED"))
        if req.quantity > held - selling:
            raise RuntimeError(f"refusing to sell {req.quantity} {req.tradingsymbol}: "
                               f"{held} held, {selling} already being sold")

    def cancel_order(self, order_id: str) -> None:
        self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)

    def get_orders(self) -> list[dict]:
        return self.kite.orders()

    # ── GTT ──
    def place_gtt(self, *, tradingsymbol: str, exchange: str, trigger_price: float, last_price: float,
                  quantity: int, side: str, product: str = "NRML", order_type: str = "LIMIT",
                  price: float | None = None) -> str:
        if config.PAPER_TRADE or not config.TRADING_ENABLED:
            raise RuntimeError("live orders are off (PAPER_TRADE / TRADING_ENABLED)")
        res = self.kite.place_gtt(
            trigger_type=self.kite.GTT_TYPE_SINGLE, tradingsymbol=tradingsymbol, exchange=exchange,
            trigger_values=[float(trigger_price)], last_price=float(last_price),
            orders=[{"transaction_type": side, "quantity": int(quantity), "order_type": order_type,
                     "product": product, "price": float(price if price is not None else trigger_price)}])
        return str(res["trigger_id"])

    def place_oco_gtt(self, *, tradingsymbol: str, exchange: str, stop: tuple[float, float],
                      target: tuple[float, float], last_price: float, quantity: int) -> str:
        """Stop and target in one GTT: when one fires Zerodha drops the other.
        Each leg is (trigger, limit price)."""
        if config.PAPER_TRADE or not config.TRADING_ENABLED:
            raise RuntimeError("live orders are off (PAPER_TRADE / TRADING_ENABLED)")
        res = self.kite.place_gtt(
            trigger_type=self.kite.GTT_TYPE_OCO, tradingsymbol=tradingsymbol, exchange=exchange,
            trigger_values=[float(stop[0]), float(target[0])], last_price=float(last_price),
            orders=[{"transaction_type": "SELL", "quantity": int(quantity), "order_type": "LIMIT",
                     "product": "NRML", "price": float(leg[1])} for leg in (stop, target)])
        return str(res["trigger_id"])

    def get_gtts(self) -> list[dict]:
        return self.kite.get_gtts() or []

    def delete_gtt(self, trigger_id) -> None:
        self.kite.delete_gtt(trigger_id=trigger_id)

    # ── reads ──
    def get_positions(self, kind: str = "day") -> list[Position]:
        return [Position(p["tradingsymbol"], p["exchange"], p["quantity"], p["average_price"],
                         p["pnl"], p["product"], p.get("last_price", 0.0))
                for p in self.kite.positions().get(kind, [])]

    def get_quote(self, instruments: list[str]) -> dict:
        return self.kite.quote(instruments)

    def get_historical_data(self, instrument_token: int, from_date, to_date, interval: str) -> list[dict]:
        return self.kite.historical_data(instrument_token, from_date, to_date, interval)

    def get_instruments(self, exchange: str) -> list[dict]:
        """The dump is several MB and identical for everyone: fetch it once a day."""
        with _instruments_lock:
            cached = _instruments.get(exchange)
            if not cached or cached[0] != date.today():
                cached = _instruments[exchange] = (date.today(), self.kite.instruments(exchange) or [])
            return cached[1]


def get_user_broker(db, user_id: int) -> Broker:
    kite = zerodha_auth.kite_for_user(db, user_id)
    if kite is None:
        raise RuntimeError("Zerodha is not connected today")
    return Broker(kite)
