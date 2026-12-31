"""Schedules the engines, Mon-Fri 09:15-15:30: the three OI Lab ones in QuantFlux's order, and
Premium Pulse in a loop of its own so that neither can delay the other."""
from __future__ import annotations

import asyncio
import logging
from datetime import date

from app import access
from app.broker import get_user_broker
from app.db import get_db_session, models
from app.engines import bias_tape
from app.engines import indices as IX
from app.engines.gap_score_orb.engine import ENGINE as ORB
from app.engines.oi_autotrade import config as AUTO_CFG
from app.engines.oi_autotrade.engine import ENGINE as AUTO
from app.engines.premium_pulse.engine import ENGINE as PULSE
from app.engines.scalper.engine import ENGINE as SCALPER

logger = logging.getLogger("engines")

ENGINES = (("Auto Trade", AUTO.check), ("Scalper", SCALPER.check), ("ORB", ORB.tick))


def _points(itm: int, lots: int, target: float, stop: float) -> dict:
    return {"itm_points": itm, "lots": lots, "call_threshold": 20, "put_threshold": -20,
            "target": {"kind": "points", "value": target},
            "stop": {"enabled": True, "kind": "points", "value": stop}}


# The user's own QuantFlux Auto Trade settings as of 2026-12-30. Mode is left on paper.
AUTO_TRADE_START = {"indices": {
    "NIFTY": _points(200, 5, 120, 100),
    "SENSEX": _points(300, 6, 250, 300),
    "BANKNIFTY": _points(0, 1, 200, 200),
}}


def ensure_settings(db, user_id: int) -> None:
    S = models.StrategyConfig
    if db.query(S).filter(S.user_id == user_id, S.strategy_name == AUTO_CFG.CONFIG_NAME).first() is None:
        AUTO_CFG.save(db, user_id, AUTO_TRADE_START)


def ensure_all_settings() -> None:
    db = get_db_session()
    try:
        for (uid,) in db.query(models.User.id).all():
            ensure_settings(db, uid)
    finally:
        db.close()


def _each_connected_user(run) -> None:
    db = get_db_session()
    try:
        S = models.ZerodhaSession
        users = [uid for (uid,) in db.query(S.user_id).filter(S.login_date == date.today())]
        for uid in users:
            # Without trading access only positions that are already open are managed; access.py
            # has paused the engines, so nothing new is bought.
            user = db.get(models.User, uid)
            if not access.may_trade(user) and not any(access.open_positions(db, uid).values()):
                continue
            try:
                broker = get_user_broker(db, uid)
            except Exception as exc:
                logger.warning("user %s skipped: %s", uid, exc)
                continue
            run(db, uid, broker)
    finally:
        db.close()


def run_engines_once() -> None:
    def run(db, uid, broker):
        for name, check in ENGINES:
            try:
                check(db, uid, broker)
            except Exception:
                db.rollback()
                logger.exception("%s failed for user %s", name, uid)
    _each_connected_user(run)


def run_premium_pulse_once() -> None:
    def run(db, uid, broker):
        try:
            PULSE.check(db, uid, broker)
        except Exception:
            db.rollback()
            logger.exception("Premium Pulse failed for user %s", uid)
    _each_connected_user(run)


def sync_tape_once() -> None:
    db = get_db_session()
    try:
        bias_tape.sync(db)
    finally:
        db.close()


def in_session() -> bool:
    now = IX.now_ist()
    return now.weekday() < 5 and IX.SESSION_OPEN_MIN <= now.hour * 60 + now.minute <= IX.SESSION_CLOSE_MIN


async def loop(step, every_s: float, idle=None) -> None:
    """The tape and the engines each get their own loop, so a slow QuantFlux
    response can never delay an exit."""
    executor = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(every_s)
        if not in_session():
            if idle:
                idle()
            continue
        try:
            await executor.run_in_executor(None, step)
        except Exception:
            logger.exception("%s failed", step.__name__)
