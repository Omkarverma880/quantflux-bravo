"""What the Premium Pulse desk shows. Reads the database and the engine's memory; never calls Zerodha."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import or_

from app import zerodha_auth
from app.engines import indices as IX
from app.engines.premium_pulse import calendar as CAL
from app.engines.premium_pulse import config as CFG
from app.engines.premium_pulse.engine import ENGINE, SIDES, live_block
from app.engines.premium_pulse.models import ACTIVE, PulseGtt, PulseLog, PulseOrder, PulseSelection, PulseTrade


def _iso(value):
    return value.isoformat(timespec="seconds") if isinstance(value, datetime) else value.isoformat() if value else None


def _dict(row, *skip) -> dict:
    out = {}
    for col in row.__table__.columns:
        if col.name not in ("user_id", *skip):
            value = getattr(row, col.name)
            out[col.name] = _iso(value) if hasattr(value, "isoformat") else value
    return out


def _trades(db, rows: list[PulseTrade]) -> list[dict]:
    ids = [t.id for t in rows]
    orders, gtts = {}, {}
    for o in db.query(PulseOrder).filter(PulseOrder.trade_id.in_(ids)).order_by(PulseOrder.id):
        orders.setdefault(o.trade_id, []).append(_dict(o, "trade_id"))
    for g in db.query(PulseGtt).filter(PulseGtt.trade_id.in_(ids)).order_by(PulseGtt.seq):
        gtts.setdefault(g.trade_id, []).append(_dict(g, "trade_id"))
    out = []
    for t in rows:
        d = _dict(t, "version")
        d["orders"], d["gtts"] = orders.get(t.id, []), gtts.get(t.id, [])
        d["unrealised"] = (round((t.ltp - t.entry_price) * t.qty, 2)
                           if t.state in ("OPEN", "EXITING") and t.ltp and t.entry_price else None)
        d["overnight"] = t.state in ("OPEN", "EXITING") and t.trade_date < IX.now_ist().date()
        out.append(d)
    return out


def alerts(db, user_id: int) -> list[str]:
    T = PulseTrade
    out = [f"Premium Pulse {t.index_key} {t.side} {t.tradingsymbol}: {t.attention}"
           for t in db.query(T).filter(T.user_id == user_id, T.attention.isnot(None))]
    live = db.query(T).filter(T.user_id == user_id, T.mode == "live", T.state.in_(ACTIVE)).count()
    if live and not zerodha_auth.is_authenticated(db, user_id):
        out.append(f"Premium Pulse has {live} live position(s) and Zerodha is not connected. The stop GTT still "
                   "works at Zerodha, but the desk cannot check it or make the scheduled exit. Connect Zerodha.")
    return out


def _entry_status(cfg, s: Optional[PulseSelection], t: Optional[PulseTrade], now: datetime, ltp) -> str:
    if t is not None:
        return {"ENTRY_PENDING": "Buying", "OPEN": "Holding", "EXITING": "Selling", "CLOSED": "Closed",
                "FAILED": "Buy failed"}[t.state]
    if s is None:
        return "Waiting for selection"
    if s.status == "SKIPPED":
        return "Skipped"
    minute = now.hour * 60 + now.minute
    if minute >= cfg["entry_until"]:
        return "No entry today"
    if s.signal_at:
        if cfg["entries_stopped"]:
            return "Triggered, entries stopped"
        if cfg["indices"][s.index_key]["mode"] == "live" and live_block():
            return "Triggered, live orders blocked"
        return "Triggered"
    return "Entries stopped" if cfg["entries_stopped"] else "Watching" if ltp else "No live price"


def desk(db, user_id: int) -> dict:
    now, cfg = IX.now_ist(), CFG.load(db, user_id)
    today, T = now.date(), PulseTrade
    feed = ENGINE.feeds.get(user_id)
    status = ENGINE.status.get(user_id) or {}
    selections = {(s.index_key, s.side): s for s in db.query(PulseSelection).filter(
        PulseSelection.user_id == user_id, PulseSelection.trade_date == today)}
    rows = db.query(T).filter(T.user_id == user_id, or_(
        T.state.in_(ACTIVE), T.trade_date == today, T.attention.isnot(None),
        T.exit_time >= datetime(today.year, today.month, today.day))).order_by(T.id.desc()).all()
    todays = {(t.index_key, t.side): t for t in rows if t.trade_date == today}

    sides = []
    for ix in CFG.INDICES:
        for side in SIDES:
            s, t = selections.get((ix, side)), todays.get((ix, side))
            price = feed.prices.get(s.instrument_token) if feed and s and s.instrument_token else None
            ltp = price.ltp if price else t.ltp if t else None
            sides.append({
                "index": ix, "side": side, "selection": _dict(s) if s else None, "trade_id": t.id if t else None,
                "ltp": ltp, "ltp_at": _iso(price.received) if price else _iso(t.ltp_at) if t else None,
                "stale": bool(price and not price.fresh(now)),
                "change_pct": round((ltp / s.reference_premium - 1) * 100, 1) if ltp and s and s.reference_premium else None,
                "status": _entry_status(cfg, s, t, now, ltp)})

    trades = _trades(db, rows)
    active = [t for t in trades if t["state"] in ACTIVE]
    due = sorted(t["exit_due"] for t in active if t["exit_due"])
    open_ = CAL.market_open(now)
    beat = status.get("at")

    def money(mode: str) -> dict:
        mine = [t for t in trades if t["mode"] == mode]
        return {"realised": round(sum(t["net_pnl"] or 0 for t in mine if (t["exit_time"] or "")[:10] == today.isoformat()), 2),
                "unrealised": round(sum(t["unrealised"] or 0 for t in mine), 2)}

    connected = zerodha_auth.is_authenticated(db, user_id)
    return {
        "now": _iso(now), "config": cfg, "limits": {k: v[1:] for k, v in CFG.LIMITS.items()}, "max_lots": CFG.MAX_LOTS,
        "market": {"open": open_, "trading_day": CAL.is_trading_day(today), "next_day": _iso(CAL.next_trading_day(today)),
                   "warning": CAL.warning(today)},
        "broker_connected": connected,
        "engine": {"at": _iso(beat), "ok": bool(open_ and beat and (now - beat).total_seconds() < 20 and not status.get("errors")),
                   "errors": status.get("errors") or [], "feed": feed.state() if feed else "off",
                   "quotes_error": feed.error if feed else None},
        "live_blocked": live_block(),
        "sides": sides, "positions": active, "finished": [t for t in trades if t["state"] not in ACTIVE],
        "next_exit": due[0] if due else None,
        "pnl": {"paper": money("paper"), "live": money("live")},
        "alerts": alerts(db, user_id),
    }


def history(db, user_id: int, limit: int) -> dict:
    T = PulseTrade
    rows = db.query(T).filter(T.user_id == user_id, T.state.in_(("CLOSED", "FAILED"))).order_by(T.id.desc()).limit(limit).all()
    return {"trades": _trades(db, rows)}


def log(db, user_id: int, trade_id: Optional[int], limit: int) -> dict:
    q = db.query(PulseLog).filter(PulseLog.user_id == user_id)
    if trade_id:
        q = q.filter(PulseLog.trade_id == trade_id)
    return {"log": [_dict(r) for r in q.order_by(PulseLog.id.desc()).limit(limit)]}


def order_tags(db, user_id: int) -> dict[str, str]:
    """Order id to tag. Orders sent by a GTT reach Zerodha without one."""
    return {o.order_id: o.tag for o in db.query(PulseOrder).filter(
        PulseOrder.user_id == user_id, PulseOrder.order_id.isnot(None)) if not o.order_id.startswith("PAPER")}
