"""
Premium Pulse desk.

    GET  /desk            settings, locked contracts, positions, health
    GET  /history         finished trades with their orders and GTTs
    GET  /log             audit trail, optionally for one trade
    POST /config          settings; cannot switch an index to live
    POST /mode            paper or live for one index; live needs the index name typed as confirmation
    POST /entries         emergency stop for new entries, on or off
    POST /exit            sell one position, or all of them
    POST /trades/{id}/ack hide a trade's alert
"""
from __future__ import annotations

import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import zerodha_auth
from app.auth import require_user
from app.db import get_db
from app.engines.premium_pulse import config as CFG
from app.engines.premium_pulse import view
from app.engines.premium_pulse.engine import ENGINE, Tick, live_block
from app.engines.premium_pulse.models import PulseTrade
from app.engines import indices as IX

router = APIRouter()
logger = logging.getLogger("premium_pulse")


class ConfigReq(BaseModel):
    updates: dict


class ModeReq(BaseModel):
    index: Literal["NIFTY", "SENSEX"]
    mode: Literal["paper", "live"]
    confirm: str = ""


class EntriesReq(BaseModel):
    stopped: bool


class ExitReq(BaseModel):
    trade_id: Optional[int] = None
    all: bool = False


def _save(db: Session, user_id: int, updates: dict, event: str) -> dict:
    try:
        cfg = CFG.save(db, user_id, updates)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(422, str(exc))
    Tick(db, user_id, None, cfg, IX.now_ist()).log(event, changed=updates)
    db.commit()
    return cfg


@router.get("/desk")
def desk(user_id: int = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    return view.desk(db, user_id)


@router.get("/history")
def history(limit: int = Query(100, ge=1, le=500), user_id: int = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    return view.history(db, user_id, limit)


@router.get("/log")
def log(trade_id: Optional[int] = None, limit: int = Query(200, ge=1, le=1000),
        user_id: int = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    return view.log(db, user_id, trade_id, limit)


@router.post("/config")
def config(req: ConfigReq, user_id: int = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    indices = req.updates.get("indices") or {}
    if isinstance(indices, dict) and any(isinstance(v, dict) and "mode" in v for v in indices.values()):
        raise HTTPException(422, "Use the paper/live switch to change the mode.")
    return {"config": _save(db, user_id, req.updates, "SETTINGS")}


@router.post("/mode")
def mode(req: ModeReq, user_id: int = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    if req.mode == "live":
        if req.confirm.strip().upper() != req.index:
            raise HTTPException(422, f"Type {req.index} to confirm live trading.")
        if live_block():
            raise HTTPException(409, f"Live trading is off for the whole app: {live_block()}.")
    return {"config": _save(db, user_id, {"indices": {req.index: {"mode": req.mode}}}, "MODE")}


@router.post("/entries")
def entries(req: EntriesReq, user_id: int = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    return {"config": _save(db, user_id, {"entries_stopped": req.stopped}, "ENTRIES")}


@router.post("/exit")
def exit_position(req: ExitReq, user_id: int = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    if (req.trade_id is None) != req.all:
        raise HTTPException(422, "Name one position, or ask for all of them.")
    if not zerodha_auth.is_authenticated(db, user_id):
        raise HTTPException(409, "Zerodha is not connected, so nothing can be sold from here. Use Kite.")
    try:
        return {"selling": ENGINE.request_exit(db, user_id, req.trade_id)}
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.post("/trades/{trade_id}/ack")
def acknowledge(trade_id: int, user_id: int = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    with ENGINE.lock(user_id):
        t = db.query(PulseTrade).filter(PulseTrade.id == trade_id, PulseTrade.user_id == user_id).first()
        if t is None:
            raise HTTPException(404, "No such trade.")
        t.attention = None
        db.commit()
    return {"ok": True}
