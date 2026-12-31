"""Premium Pulse settings, one row per user in strategy_configs."""
from __future__ import annotations

import copy

from app.db.models import StrategyConfig

CONFIG_NAME = "premium_pulse"
INDICES = ("NIFTY", "SENSEX")
EXIT_MODES = ("next_day", "hold")

DEFAULTS = {
    "indices": {ix: {"enabled": True, "mode": "paper", "lots": 1} for ix in INDICES},
    "entries_stopped": False,       # the emergency stop: no new entries, open positions still managed
    "select_at": 560,               # 09:20, minutes from midnight IST
    "select_grace_min": 2,          # how late the selection may still be made
    "premium_min": 55.0,
    "premium_max": 75.0,
    "premium_preferred": 62.5,
    "trigger_pct": 50.0,            # buy at reference + this
    "stop_pct": 50.0,               # below the average fill; cannot be switched off
    "target_on": False,
    "target_pct": 50.0,
    "exit_mode": "next_day",        # with the target on: next_day, or hold until target/stop/expiry
    "exit_at": 565,                 # 09:25 on the next trading day
    "expiry_exit_at": 915,          # 15:15 on expiry day, for positions held that long
    "entry_until": 915,             # 15:15
    "fill_timeout_s": 15,           # an unfilled buy is cancelled after this
    "max_entry_attempts": 2,        # a refused or unfilled buy may be tried again; never after a fill
    "stop_limit_pct": 10.0,         # the GTT's limit price, this far under its trigger
    "paper_slippage_pct": 0.5,
}

# key: (type, lowest, highest)
LIMITS = {
    "select_at": (int, 556, 900), "select_grace_min": (int, 0, 60),
    "premium_min": (float, 1, 5000), "premium_max": (float, 1, 5000), "premium_preferred": (float, 1, 5000),
    "trigger_pct": (float, 1, 500), "stop_pct": (float, 5, 90), "target_pct": (float, 1, 1000),
    "exit_at": (int, 556, 920), "expiry_exit_at": (int, 556, 920), "entry_until": (int, 557, 920),
    "fill_timeout_s": (int, 5, 120), "max_entry_attempts": (int, 1, 3),
    "stop_limit_pct": (float, 1, 30), "paper_slippage_pct": (float, 0, 10),
}
# 25 lots stays under the exchange freeze quantity of both indices, so one order is always enough.
MAX_LOTS = 25


def _merge(base: dict, updates: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (updates or {}).items():
        if key == "indices":
            for ix, fields in (value or {}).items():
                if ix not in INDICES:
                    raise ValueError(f"unknown index {ix}")
                unknown = set(fields) - {"enabled", "mode", "lots"}
                if unknown:
                    raise ValueError(f"unknown setting {', '.join(sorted(unknown))}")
                out["indices"][ix].update(fields)
        elif key in DEFAULTS:
            out[key] = value
        else:
            raise ValueError(f"unknown setting {key}")
    return out


def validate(cfg: dict) -> dict:
    for key, (kind, low, high) in LIMITS.items():
        try:
            value = kind(cfg[key])
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a number")
        if not low <= value <= high:        # also refuses NaN
            raise ValueError(f"{key} must be between {low} and {high}")
        cfg[key] = value
    if not cfg["premium_min"] <= cfg["premium_preferred"] <= cfg["premium_max"]:
        raise ValueError("the preferred premium must be inside the premium range")
    if cfg["entry_until"] <= cfg["select_at"]:
        raise ValueError("the entry cutoff must be after the selection time")
    if cfg["exit_mode"] not in EXIT_MODES:
        raise ValueError(f"exit_mode must be one of {', '.join(EXIT_MODES)}")
    for key in ("target_on", "entries_stopped"):
        if not isinstance(cfg[key], bool):
            raise ValueError(f"{key} must be true or false")
    for ix, c in cfg["indices"].items():
        if c["mode"] not in ("paper", "live"):
            raise ValueError("mode must be paper or live")
        if not isinstance(c["enabled"], bool):
            raise ValueError("enabled must be true or false")
        if isinstance(c["lots"], bool) or not str(c["lots"]).isdigit() or not 1 <= int(c["lots"]) <= MAX_LOTS:
            raise ValueError(f"{ix} lots must be a whole number from 1 to {MAX_LOTS}")
        c["lots"] = int(c["lots"])
    return cfg


def _row(db, user_id: int):
    return (db.query(StrategyConfig)
              .filter(StrategyConfig.user_id == user_id, StrategyConfig.strategy_name == CONFIG_NAME).first())


def load(db, user_id: int) -> dict:
    row = _row(db, user_id)
    return validate(_merge(DEFAULTS, row.config if row else {}))


def save(db, user_id: int, updates: dict) -> dict:
    cfg = validate(_merge(load(db, user_id), updates))
    row = _row(db, user_id)
    if row is None:
        db.add(StrategyConfig(user_id=user_id, strategy_name=CONFIG_NAME, config=cfg))
    else:
        row.config = cfg
    db.commit()
    return cfg
