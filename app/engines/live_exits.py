"""
Closing a live position, for Scalper and ORB.

A trade may only be marked closed once Zerodha shows the shares sold (or no longer
held). Every step reads Zerodha's order book first, so a restart, a timeout or a
rejected order leads to a retry of what is still unsold and never to a second sale.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from app import config
from app.broker import Exchange, OrderRequest, OrderSide, ProductType
from app.engines import indices as IX

logger = logging.getLogger("live_exits")

FINAL = ("COMPLETE", "REJECTED", "CANCELLED")
RETRY_S = (5, 10, 20, 30)       # wait after each attempt; the last one repeats
UNFILLED_S = 30                 # cancel a sell still waiting after this, then sell at the new price

_attempts: dict[str, tuple[int, datetime]] = {}     # position -> attempts, next one allowed at
_waiting_since: dict[str, datetime] = {}            # order id -> first seen unfilled
problems: dict[str, str] = {}                       # position -> why it is not sold yet, for the UI


@dataclass
class Sold:
    price: Optional[float] = None       # average fill; None when it was not sold by us
    order_id: Optional[str] = None


def market_open() -> bool:
    now = IX.now_ist()
    return now.weekday() < 5 and IX.SESSION_OPEN_MIN <= now.hour * 60 + now.minute < IX.SESSION_CLOSE_MIN


def sell(broker, position: str, symbol: str, exchange: str, qty: int, tag: str) -> Optional[Sold]:
    """Do the next thing needed to sell ``qty``. Returns None until it is all sold.

    ``tag`` starts every sell order of this position and of no other one.
    """
    if broker is None or not market_open():
        problems[position] = "waiting for the market and a Zerodha login"
        return None
    if config.PAPER_TRADE or not config.TRADING_ENABLED:
        problems[position] = "live orders are off (PAPER_TRADE / TRADING_ENABLED)"
        return None
    now = IX.now_ist()
    try:
        mine = [o for o in broker.get_orders()
                if o["transaction_type"] == "SELL" and str(o.get("tag") or "").startswith(tag)]
        filled = [o for o in mine if o.get("filled_quantity")]
        sold = sum(o["filled_quantity"] for o in filled)
        waiting = [o for o in mine if o["status"] not in FINAL]
        if sold < qty and waiting:
            problems[position] = "sell order waiting to fill"
            for o in waiting:
                oid = str(o["order_id"])
                if now - _waiting_since.setdefault(oid, now) >= timedelta(seconds=UNFILLED_S):
                    broker.cancel_order(oid)
            return None
        held = sum(p.quantity for p in broker.get_positions("net") if p.tradingsymbol == symbol)
        left = min(qty - sold, held)
        if left <= 0:
            _attempts.pop(position, None)
            problems.pop(position, None)
            if not filled:
                return Sold()
            value = sum(o["filled_quantity"] * o["average_price"] for o in filled)
            return Sold(value / sold, str(filled[-1]["order_id"]))
        count, next_at = _attempts.get(position, (0, now))
        if now < next_at:
            return None
        if mine:
            problems[position] = f"sell {mine[-1]['status'].lower()}: {mine[-1].get('status_message') or 'no reason given'}"
        _attempts[position] = (count + 1, now + timedelta(seconds=RETRY_S[min(count, len(RETRY_S) - 1)]))
        broker.place_order(OrderRequest(symbol, Exchange(exchange), OrderSide.SELL, left,
                                        product=ProductType.NRML, tag=f"{tag}{count or ''}"))
    except Exception as exc:
        problems[position] = str(exc)[:200]
        logger.warning("%s not sold yet: %s", position, exc)
    return None


# ── Scalper ──
def _note(t, **values) -> None:
    t.config_snapshot = {**(t.config_snapshot or {}), **values}


def is_live(t) -> bool:
    return (t.config_snapshot or {}).get("mode") == "live"


def bought(t, broker) -> bool:
    """True once the entry is confirmed. A buy that never filled turns the trade into a
    paper one, as the engine already does when the order is refused outright."""
    snap = t.config_snapshot or {}
    if snap.get("broker_buy_done"):
        return True
    if broker is None:
        return False
    oid, tag = snap.get("broker_entry_order_id"), f"SCALP{t.id}"
    try:
        order = next((o for o in broker.get_orders()
                      if str(o["order_id"]) == oid or (not oid and o.get("tag") == tag)), None)
    except Exception as exc:
        logger.warning("scalper #%s: cannot read orders: %s", t.id, exc)
        return False
    if order is None:
        if oid and t.signal_date == IX.now_ist().date():
            return False
        if oid:     # Zerodha lists only today's orders; what is held decides the rest
            _note(t, broker_buy_done=True)
            return True
        _note(t, mode="paper", live_why="no buy order reached Zerodha")
        return False
    if order["status"] not in FINAL:
        return False
    if not order.get("filled_quantity"):
        _note(t, mode="paper", live_why=f"buy {order['status'].lower()}: {order.get('status_message') or ''}")
        return False
    _note(t, broker_buy_done=True, broker_symbol=order["tradingsymbol"], broker_qty=order["filled_quantity"],
          broker_exchange=order.get("exchange") or snap.get("broker_exchange") or t.option_exchange)
    t.option_symbol, t.option_qty = order["tradingsymbol"], order["filled_quantity"]
    t.option_entry_premium, t.option_source = float(order["average_price"]), "broker_order"
    return True


def close_scalper(t, broker, reason: str) -> Optional[Sold]:
    """None while a live trade still has to be sold. Paper trades close at once."""
    if not is_live(t):
        return Sold()
    _note(t, exit_pending=(t.config_snapshot or {}).get("exit_pending") or reason)
    if not bought(t, broker):
        if not is_live(t):
            return Sold()
        problems[f"scalper {t.id}"] = "waiting for the buy order's result"
        return None
    snap = t.config_snapshot
    return sell(broker, f"scalper {t.id}", snap["broker_symbol"], snap["broker_exchange"],
                int(snap["broker_qty"]), f"SCALPX{t.id}T")
