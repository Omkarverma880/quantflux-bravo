"""One-line status of each engine, for the dashboard."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import auth
from app.db import get_db
from app.engines.gap_score_orb import config as ORB
from app.engines.oi_autotrade import config as AUTO
from app.engines.premium_pulse import config as PULSE
from app.engines.premium_pulse import view as PULSE_VIEW
from app.engines.scalper import config as SCALPER

router = APIRouter()


@router.get("/status")
def status(user_id: int = Depends(auth.require_user), db: Session = Depends(get_db)) -> dict:
    out = []
    for name, module in (("Auto Trade", AUTO), ("Scalper", SCALPER), ("ORB", ORB)):
        cfg = module.load(db, user_id)
        out.append({"name": name, "running": bool(cfg["running"]),
                    "live": [k for k, v in cfg["indices"].items() if v.get("enabled") and v.get("mode") == "live"]})
    cfg = PULSE.load(db, user_id)
    out.append({"name": "Premium Pulse", "running": not cfg["entries_stopped"],
                "live": [k for k, v in cfg["indices"].items() if v["enabled"] and v["mode"] == "live"]})
    return {"engines": out, "alerts": PULSE_VIEW.alerts(db, user_id)}
