"""
Local copy of QuantFlux's minute-by-minute score, for the engines to read.

Scores are only copied from the public API, never computed. QuantFlux writes each
minute once and does not revise it, so rows are inserted and left alone.
"""
from __future__ import annotations

import logging
import time
from datetime import date

from app import quantflux_client as api
from app.db.models import OIBiasTick
from app.engines import indices as IX

logger = logging.getLogger("bias_tape")

DEFAULT_INDICES = ("NIFTY", "SENSEX", "BANKNIFTY")
_FIELDS = ("label", "spot", "spot_change_pct", "pcr_oi", "max_pain", "straddle", "atm_iv", "dte")
_BACKFILL_EVERY_S = 60
_backfilled_at: dict[str, float] = {}


def _add(db, index: str, day: date, minute: int, score, src: dict) -> None:
    exp = src.get("expiry")
    db.add(OIBiasTick(index_key=index, trading_date=day, minute=minute, score=score,
                      expiry=date.fromisoformat(exp) if exp else None,
                      **{f: src.get(f) for f in _FIELDS}))


def _minutes(db, index: str, day: date) -> set[int]:
    return {m for (m,) in db.query(OIBiasTick.minute)
            .filter(OIBiasTick.index_key == index, OIBiasTick.trading_date == day)}


def _sync_index(db, index: str, today: date) -> None:
    snap = api.oi_score_latest(index)
    if not snap.get("available") or snap.get("trading_date") != today.isoformat():
        return
    have = _minutes(db, index, today)
    minute = int(snap["minute"])
    previous = max((m for m in have if m < minute), default=IX.SESSION_OPEN_MIN - 1)
    if minute not in have:
        _add(db, index, today, minute, snap.get("score"), snap)
        db.commit()
        have.add(minute)
    # A restart or an outage leaves a hole. ORB needs the exact 09:19 row, so fill it.
    if previous < minute - 1 and time.monotonic() - _backfilled_at.get(index, -1e9) >= _BACKFILL_EVERY_S:
        _backfilled_at[index] = time.monotonic()
        for bar in api.oi_score_day(index, today.isoformat(), 1).get("bars") or []:
            if int(bar["minute"]) not in have:
                _add(db, index, today, int(bar["minute"]), bar.get("score_close"), bar)
        db.commit()


def sync(db) -> None:
    today = IX.now_ist().date()
    for index in DEFAULT_INDICES:
        try:
            _sync_index(db, index, today)
        except Exception as exc:
            db.rollback()
            logger.warning("%s: score not copied from QuantFlux: %s", index, exc)
