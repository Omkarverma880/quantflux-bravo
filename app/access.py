"""
Who may see what. The admin is the user named in ADMIN_USERNAME and sees everything. Everyone
else waits for approval, then sees only the sections the admin switched on for them.

A new research page needs one line in SECTIONS, ``Depends(auth.needs("<key>"))`` on its router
in server.py, and ``needs: '<key>'`` on its page in frontend/src/pages.jsx.
"""
from __future__ import annotations

import logging

from sqlalchemy import func

from app import config
from app.db import models
from app.engines.gap_score_orb.models import GsoTrade
from app.engines.premium_pulse.models import ACTIVE as PULSE_ACTIVE
from app.engines.premium_pulse.models import PulseTrade
from app.engines.scalper.models import ScalperTrade

logger = logging.getLogger("access")

SECTIONS = {
    "score": "OI score",
    "trading": "Trading: dashboard, history, engines and their own Zerodha keys (includes OI score)",
}
PENDING, APPROVED, BLOCKED = "pending", "approved", "blocked"


def is_admin(user) -> bool:
    name = config.ADMIN_USERNAME
    return bool(name) and (user.username == name or ("@" in name and user.email == name))


def status(user) -> str:
    """Accounts from before approvals existed have no status: they wait like new ones."""
    return APPROVED if is_admin(user) else user.status or PENDING


def sections(user) -> list[str]:
    if is_admin(user):
        return list(SECTIONS)
    return [s for s in SECTIONS if s in (user.access or [])] if status(user) == APPROVED else []


def may_trade(user) -> bool:
    return "trading" in sections(user)


def open_positions(db, user_id: int) -> dict[str, int]:
    """{"live": n, "paper": n} over every engine."""
    out = {"live": 0, "paper": 0}
    P = models.OIAutoPosition
    for table, states in ((P, ("PENDING_ENTRY", "OPEN", "EXIT_PENDING")), (PulseTrade, PULSE_ACTIVE),
                          (GsoTrade, ("PENDING_ENTRY", "OPEN", "SQUARE_OFF_PENDING"))):
        for mode, n in (db.query(table.mode, func.count()).filter(table.user_id == user_id, table.state.in_(states))
                          .group_by(table.mode)):
            out["live" if mode == "live" else "paper"] += n
    for t in db.query(ScalperTrade).filter(ScalperTrade.user_id == user_id, ScalperTrade.source == "paper",
                                           ScalperTrade.state == "OPEN"):
        out["live" if (t.config_snapshot or {}).get("mode") == "live" else "paper"] += 1
    return out


def stop_entries(db, user_id: int) -> None:
    """Pauses every engine, so nothing starts by itself if trading is allowed again later.
    Open positions are still managed to their exit."""
    S = models.StrategyConfig
    for row in db.query(S).filter(S.user_id == user_id):
        key, off = ("entries_stopped", True) if row.strategy_name == "premium_pulse" else ("running", False)
        if (row.config or {}).get(key) is not off:
            row.config = {**(row.config or {}), key: off}
    db.commit()


def check_on_boot(db) -> None:
    users = db.query(models.User).all()
    if not any(is_admin(u) for u in users):
        # Touch nothing: this is most likely a misspelled name, not a wish to lock the owner out.
        logger.error("ADMIN_USERNAME %s: nobody is admin", "matches no user" if config.ADMIN_USERNAME else "is not set")
        return
    for u in users:
        if not may_trade(u):
            stop_entries(db, u.id)
