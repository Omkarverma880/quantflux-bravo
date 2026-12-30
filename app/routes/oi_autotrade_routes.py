"""
API routes for the OI bias auto-trader (OI Lab → Auto Trade).

    GET  /desk                    config, gates, today's signals, open positions, attention
    POST /config                  change settings; mode is paper/live and stays as set
    GET  /positions               history, optionally for one date
    POST /positions/{id}/squareoff  manual exit: cancels that position's GTT, then sells it
    POST /positions/{id}/exits    move an open position's target and/or stop loss
    POST /backtest                start a backtest job
    GET  /backtest/{job_id}       poll it

A live order needs the desk in live mode AND the app out of paper mode AND the risk fence
down. That check lives in ``research.oi_autotrade.engine._live_allowed``; nothing here
bypasses it. Nothing in the OI Lab itself is changed by these routes.
"""
from __future__ import annotations

import math
import threading
import time
import traceback
import uuid
from datetime import date
from functools import wraps

import numpy as np
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import require_user as login_required
from app.broker import get_user_broker
from app.db import get_db
from app.engines.host import get_logger
from app.engines.oi_autotrade import config as CFG
from app.engines.oi_autotrade import engine as E

router = APIRouter()
logger = get_logger("api.oi_autotrade")


def json_safe(o):
    if isinstance(o, (np.floating, float)):
        o = float(o)
        return o if math.isfinite(o) else None
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.ndarray):
        return [json_safe(v) for v in o.tolist()]
    if isinstance(o, dict):
        return {str(k): json_safe(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [json_safe(v) for v in o]
    if hasattr(o, "isoformat"):
        return o.isoformat()
    return o


def safe(name: str):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **k):
            try:
                out = fn(*a, **k)
                return json_safe(out) if isinstance(out, (dict, list)) else out
            except ValueError as exc:
                return {"status": "error", "message": str(exc)[:300]}
            except Exception as exc:
                logger.error("%s failed: %s | %s", name, exc, traceback.format_exc())
                return {"status": "error",
                        "message": f"{name}: {type(exc).__name__} — {exc}"[:300]}
        return wrapper
    return deco


def _broker(db: Session, user_id: int):
    from app import zerodha_auth as UserZerodhaAuth
    try:
        if not UserZerodhaAuth.is_authenticated(db, user_id):
            return None
    except Exception:
        return None
    return get_user_broker(db, user_id)


class ConfigReq(BaseModel):
    updates: dict = {}


class RunReq(BaseModel):
    config: dict = {}


class ExitsReq(BaseModel):
    target_price: float | None = None
    stop_price: float | None = None
    clear_stop: bool = False


@router.get("/desk")
@safe("desk")
def desk(user_id: int = Depends(login_required), db: Session = Depends(get_db)):
    return E.dashboard(db, user_id, _broker(db, user_id))


@router.post("/config")
@safe("config")
def config(req: ConfigReq, user_id: int = Depends(login_required),
           db: Session = Depends(get_db)):
    before = CFG.modes(CFG.load(db, user_id))
    after_cfg = CFG.save(db, user_id, req.updates or {})
    after = CFG.modes(after_cfg)
    for idx in CFG.INDICES:
        if before[idx] != after[idx]:
            logger.warning("oi autotrade: user %s switched %s %s -> %s",
                           user_id, idx, before[idx], after[idx])
    after = after_cfg
    return {"status": "ok", "config": after}


@router.get("/positions")
@safe("positions")
def positions(day: str | None = None, limit: int = 200,
              user_id: int = Depends(login_required), db: Session = Depends(get_db)):
    if day:
        date.fromisoformat(day)
    return E.history(db, user_id, day, limit)


@router.post("/positions/{pos_id}/squareoff")
@safe("squareoff")
def squareoff(pos_id: int, user_id: int = Depends(login_required),
              db: Session = Depends(get_db)):
    return {"status": "ok", **E.ENGINE.square_off(db, user_id, _broker(db, user_id), pos_id)}


@router.post("/positions/{pos_id}/exits")
@safe("exits")
def exits(pos_id: int, req: ExitsReq, user_id: int = Depends(login_required),
          db: Session = Depends(get_db)):
    out = E.ENGINE.update_exits(db, user_id, _broker(db, user_id), pos_id,
                                req.target_price, req.stop_price, bool(req.clear_stop))
    return {"status": "ok" if out.get("ok") else "error", **out}

