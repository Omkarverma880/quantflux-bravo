"""
Read-only view of a user's Zerodha account, plus the order-history archive.

Nothing in this module places, modifies or cancels an order.

Kite's ``orders()`` only ever returns the current day, so lifetime analytics
exist only because every day's orders are copied into ``order_history``.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, time as dtime

from kiteconnect import exceptions as kite_exc
from sqlalchemy.orm import Session

from app import config, zerodha_auth
from app.db import get_db_session, models
from app.engines.oi_autotrade.engine import order_tags
from app.engines.premium_pulse.view import order_tags as pulse_order_tags

logger = logging.getLogger("account")

MARKET_OPEN = dtime(9, 15)
MARKET_CLOSE = dtime(15, 30)
_TERMINAL = {"COMPLETE", "REJECTED", "CANCELLED", "EXPIRED"}


def market_is_open(now: datetime) -> bool:
    return now.weekday() < 5 and MARKET_OPEN <= now.time() <= MARKET_CLOSE


def _positions(kite) -> list[dict]:
    """Net positions with P&L re-marked to the latest LTP.

    Adjusts Kite's own ``pnl`` by the price move since its snapshot, which
    keeps the realised part of a partially closed position intact.
    """
    rows = (kite.positions() or {}).get("net") or []
    live = [p for p in rows if p.get("quantity")]
    if live:
        try:
            quotes = kite.ltp([f"{p['exchange']}:{p['tradingsymbol']}" for p in live]) or {}
        except Exception as exc:
            logger.warning("LTP refresh failed, using Kite's snapshot prices: %s", exc)
            quotes = {}
        for p in live:
            last = float((quotes.get(f"{p['exchange']}:{p['tradingsymbol']}") or {}).get("last_price") or 0)
            if last > 0:
                move = last - float(p.get("last_price") or 0)
                p["pnl"] = float(p.get("pnl") or 0) + move * p["quantity"] * float(p.get("multiplier") or 1)
                p["last_price"] = last
    return [{
        "tradingsymbol": p.get("tradingsymbol"),
        "exchange": p.get("exchange"),
        "product": p.get("product"),
        "quantity": int(p.get("quantity") or 0),
        "average_price": float(p.get("average_price") or 0),
        "last_price": float(p.get("last_price") or 0),
        "pnl": round(float(p.get("pnl") or 0), 2),
    } for p in rows]


def summary(db: Session, user_id: int) -> dict:
    """Dashboard numbers. A section that could not be read is ``None``, never
    zero, so the UI cannot show a failed fetch as an empty account."""
    now = datetime.now()
    out: dict = {
        "timestamp": now.isoformat(),
        "market_status": "OPEN" if market_is_open(now) else "CLOSED",
        "paper_trade": config.PAPER_TRADE,
        "trading_enabled": config.TRADING_ENABLED,
        "connected": False,
        "session_expired": False,
        "account": None,
        "positions": None,
        "positions_count": None,
        "total_pnl": None,
        "orders_today": None,
        "warnings": [],
    }
    kite = zerodha_auth.kite_for_user(db, user_id)
    if kite is None:
        return out
    out["connected"] = True

    def section(name: str, fn):
        if out["session_expired"]:
            return None
        try:
            return fn()
        except kite_exc.TokenException:
            out["session_expired"] = True
            out["connected"] = False
        except Exception as exc:
            logger.warning("summary: %s failed for user %s: %s", name, user_id, exc)
            out["warnings"].append(f"{name}: {exc}")
        return None

    margins = section("funds", lambda: kite.margins("equity"))
    if margins is not None:
        out["account"] = {
            "available": float((margins.get("available") or {}).get("live_balance") or 0),
            "used": float((margins.get("utilised") or {}).get("debits") or 0),
            "net": float(margins.get("net") or 0),
        }
    positions = section("positions", lambda: _positions(kite))
    if positions is not None:
        out["positions"] = positions
        out["positions_count"] = sum(1 for p in positions if p["quantity"])
        out["total_pnl"] = round(sum(p["pnl"] for p in positions), 2)
    orders = section("orders", lambda: kite.orders() or [])
    if orders is not None:
        out["orders_today"] = sum(1 for o in orders if o.get("status") == "COMPLETE")
    return out


# ── order history ───────────────────────────────────────────────────────────
def _parse_time(value) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=None)
    except ValueError:
        return None


def persist_orders(db: Session, user_id: int, orders: list[dict]) -> int:
    """Upsert Kite orders keyed by (user_id, order_id)."""
    by_id = {str(o["order_id"]): o for o in orders if o.get("order_id")}
    if not by_id:
        return 0
    H = models.OrderHistory
    existing = {r.order_id: r for r in db.query(H).filter(H.user_id == user_id, H.order_id.in_(by_id)).all()}
    for oid, o in by_id.items():
        placed = _parse_time(o.get("order_timestamp") or o.get("exchange_timestamp"))
        row = existing.get(oid)
        if row is None:
            row = H(user_id=user_id, order_id=oid)
            db.add(row)
        row.order_time = placed or row.order_time
        row.order_date = (row.order_time or datetime.now()).date()
        row.tradingsymbol = o.get("tradingsymbol") or ""
        row.exchange = o.get("exchange") or ""
        row.transaction_type = o.get("transaction_type") or ""
        row.quantity = int(o.get("quantity") or 0)
        row.filled_quantity = int(o.get("filled_quantity") or 0)
        row.price = float(o.get("price") or 0)
        row.average_price = float(o.get("average_price") or 0)
        row.status = o.get("status") or ""
        row.tag = o.get("tag") or ""
        row.order_type = o.get("order_type") or ""
        row.product = o.get("product") or ""
    db.commit()
    return len(by_id)


def capture_today(db: Session, user_id: int) -> int:
    kite = zerodha_auth.kite_for_user(db, user_id)
    return persist_orders(db, user_id, kite.orders() or []) if kite else 0


def history(db: Session, user_id: int) -> list[dict]:
    """``[{date, orders}]``, newest day first, orders oldest first."""
    H = models.OrderHistory
    rows = (db.query(H).filter(H.user_id == user_id)
              .order_by(H.order_date.desc(), H.order_time.asc(), H.id.asc()).all())
    # Sells fired by a GTT reach Zerodha without a tag; the engine knows which are its own.
    tags = {**order_tags(db, user_id), **pulse_order_tags(db, user_id)}
    today = date.today()
    days: dict[str, list] = {}
    for r in rows:
        status = r.status or ""
        # Zerodha cancels unfilled orders at the close but never reports it back.
        if r.order_date < today and status not in _TERMINAL:
            status = "EXPIRED"
        days.setdefault(r.order_date.isoformat(), []).append({
            "time": r.order_time.strftime("%Y-%m-%d %H:%M:%S") if r.order_time else "",
            "tradingsymbol": r.tradingsymbol,
            "exchange": r.exchange,
            "transaction_type": r.transaction_type,
            "quantity": r.quantity,
            "price": r.price,
            "average_price": r.average_price,
            "status": status,
            "order_id": r.order_id,
            "tag": r.tag or tags.get(r.order_id, ""),
            "order_type": r.order_type,
            "product": r.product,
        })
    return [{"date": d, "orders": orders} for d, orders in days.items()]


def _capture_all_users() -> None:
    db = get_db_session()
    try:
        S = models.ZerodhaSession
        for (uid,) in db.query(S.user_id).filter(S.login_date == date.today()).all():
            try:
                capture_today(db, uid)
            except Exception as exc:
                db.rollback()
                logger.warning("order capture failed for user %s: %s", uid, exc)
    finally:
        db.close()


async def capture_loop(interval_s: int = 600) -> None:
    """Archive orders even on days nobody opens the dashboard."""
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(interval_s)
        if datetime.now().hour < 9:
            continue
        try:
            await loop.run_in_executor(None, _capture_all_users)
        except Exception:
            logger.exception("order capture loop error")
