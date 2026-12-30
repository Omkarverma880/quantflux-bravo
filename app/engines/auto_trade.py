"""
Auto Trade engine — port of QuantFlux ``research/equity_autotrade/service.py``.

Two deliberate adaptations from the upstream reference, both forced by the
hard boundaries in CLAUDE.md and the frozen public API contract:

1.  Signal source. The reference reads a per-symbol equity score tick
    (``EquityScoreTick``) straight out of QuantFlux's Postgres. Bravo has
    no access to that table — the public API exposes only the index-level
    OI bias score. This port uses one OI bias snapshot per tick as the
    market-wide direction signal. Every symbol in the watchlist trades
    off the same score; per-symbol divergence is not available here.

2.  State persistence. The reference writes positions and events to
    ``equity_auto_position`` / ``equity_auto_trade_event`` in Postgres A.
    Bravo has no positions table yet, so this engine keeps state in
    memory. A process restart drops the open-positions map; broker-side
    orders remain in Zerodha. Persisting these rows to Postgres B is the
    next step — see ``docs/strategy-rules.md``.

Rules preserved from the reference (see
``../quantflux/research/equity_autotrade/service.py``):

* entry when score ≥ ``entry_score`` inside the entry window
* ``+target_pct`` / ``-stop_pct`` exits off the entry price
* score-based exit when the score drops below ``exit_score``
* EOD square-off at ``squareoff_min``
* ``max_open_total`` and ``max_open_per_symbol == 1``
* once-per-symbol-per-day (no re-entry after today's exit)
* per-symbol ``paper_enabled`` / ``live_enabled`` opt-in (both default off)
* process-level 20 s rate-limit between ticks
* ``max_signal_age_min`` staleness guard (plus ``is_live`` from upstream)
"""
from __future__ import annotations

import logging
import threading
import time
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from app import config
from app import quantflux_client as api
from app.broker import BROKER, OrderIntent
from app.engines.base import Engine

logger = logging.getLogger("engines.auto_trade")

IST = timezone(timedelta(hours=5, minutes=30))
SESSION_OPEN_MIN = 9 * 60 + 15
SESSION_CLOSE_MIN = 15 * 60 + 30

# Mirrors the reference ``_USER_MIN_GAP_S``. The server loop already ticks
# this engine every 30 s, but keep the gate so a direct call (e.g. from an
# admin route) can't accidentally double-fire.
_RATE_LIMIT_S = 20.0

VALID_PRODUCTS = ("MIS", "CNC")


# ── Defaults — identical to ``research/equity_autotrade/config.py`` ───
# The extra ``index`` key is bravo-only: which index's OI bias drives
# entries. If changed, update ``docs/strategy-rules.md`` first.
DEFAULT_CONFIG: dict[str, Any] = {
    "running": True,
    "capital_per_trade": 20000.0,
    "target_pct": 1.0,
    "stop_pct": 0.5,
    "charges_per_trade": 40.0,
    "entry_score": 35.0,
    "exit_score": 12.0,
    "max_signal_age_min": 10,
    "entry_from_min": 9 * 60 + 20,
    "entry_cutoff_min": 14 * 60 + 45,
    "squareoff_min": 15 * 60 + 15,
    "max_open_per_symbol": 1,
    "max_open_total": 10,
    "product": "MIS",
    "index": "NIFTY",
}


@dataclass
class SymbolPref:
    """Per-symbol opt-in flags. Both default off — the user opts in."""
    symbol: str
    exchange: str = "NSE"
    paper_enabled: bool = False
    live_enabled: bool = False


@dataclass
class Position:
    """One trade. Lifecycle: PENDING → OPEN → CLOSED (or FAILED)."""
    symbol: str
    exchange: str
    side: str
    mode: str
    state: str
    signal_date: date
    signal_minute: int
    signal_score: Optional[float] = None
    signal_label: Optional[str] = None
    entry_price: Optional[float] = None
    entry_qty: Optional[int] = None
    entry_capital: Optional[float] = None
    entry_at: Optional[datetime] = None
    entry_order_id: Optional[str] = None
    entry_tag: Optional[str] = None
    target_price: Optional[float] = None
    stop_price: Optional[float] = None
    exit_price: Optional[float] = None
    exit_at: Optional[datetime] = None
    exit_reason: Optional[str] = None
    exit_order_id: Optional[str] = None
    pnl_gross: Optional[float] = None
    pnl_charges: float = 0.0
    pnl_net: Optional[float] = None
    pnl_pct: Optional[float] = None
    note: Optional[str] = None
    config_snapshot: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        d = dict(self.__dict__)
        d["signal_date"] = self.signal_date.isoformat() if self.signal_date else None
        d["entry_at"] = self.entry_at.isoformat() if self.entry_at else None
        d["exit_at"] = self.exit_at.isoformat() if self.exit_at else None
        d["signal_time"] = (
            f"{self.signal_minute // 60:02d}:{self.signal_minute % 60:02d}"
            if self.signal_minute is not None else None
        )
        return d


def _now_ist() -> datetime:
    return datetime.now(IST).replace(tzinfo=None)


def _minute_of_day(now: datetime) -> int:
    return now.hour * 60 + now.minute


class AutoTradeEngine(Engine):
    name = "auto_trade"
    tick_interval_s = 30

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._last_tick_ts = 0.0
        self._tag_seq = 0
        self.cfg: dict[str, Any] = deepcopy(DEFAULT_CONFIG)
        self.prefs: dict[tuple[str, str], SymbolPref] = {}
        self.positions: list[Position] = []

    # ── config & watchlist ────────────────────────────────────────────
    def configure(self, **updates: Any) -> dict:
        """Partial update of the config dict. Unknown keys are ignored."""
        for k, v in updates.items():
            if k in self.cfg:
                self.cfg[k] = v
        return deepcopy(self.cfg)

    def set_watchlist(self, items: list[Any]) -> list[dict]:
        """Replace the full set of tradable symbols. Each item is a
        ``SymbolPref`` or a dict with ``symbol`` (plus optional
        ``exchange``, ``paper_enabled``, ``live_enabled``)."""
        self.prefs.clear()
        for it in items:
            if isinstance(it, SymbolPref):
                p = it
            else:
                p = SymbolPref(
                    symbol=str(it["symbol"]).upper().strip(),
                    exchange=str(it.get("exchange", "NSE")).upper().strip(),
                    paper_enabled=bool(it.get("paper_enabled", False)),
                    live_enabled=bool(it.get("live_enabled", False)),
                )
            self.prefs[(p.symbol, p.exchange)] = p
        return self.watchlist()

    def set_symbol_pref(self, symbol: str, exchange: str = "NSE", *,
                        paper_enabled: Optional[bool] = None,
                        live_enabled: Optional[bool] = None) -> dict:
        key = (symbol.upper().strip(), exchange.upper().strip())
        p = self.prefs.get(key) or SymbolPref(symbol=key[0], exchange=key[1])
        if paper_enabled is not None:
            p.paper_enabled = bool(paper_enabled)
        if live_enabled is not None:
            p.live_enabled = bool(live_enabled)
        self.prefs[key] = p
        return {"symbol": p.symbol, "exchange": p.exchange,
                "paper_enabled": p.paper_enabled, "live_enabled": p.live_enabled}

    def watchlist(self) -> list[dict]:
        return [{"symbol": p.symbol, "exchange": p.exchange,
                 "paper_enabled": p.paper_enabled,
                 "live_enabled": p.live_enabled}
                for p in self.prefs.values()]

    # ── status for the UI / status endpoint ───────────────────────────
    def status(self) -> dict:
        today = _now_ist().date()
        self.state.open_positions = sum(1 for p in self.positions if p.state == "OPEN")
        self.state.pnl_today = round(
            sum((p.pnl_net or 0.0) for p in self.positions
                if p.state == "CLOSED" and p.signal_date == today),
            2,
        )
        self.state.extras.update({
            "config": deepcopy(self.cfg),
            "watchlist": self.watchlist(),
            "positions_open": [p.as_dict() for p in self.positions if p.state == "OPEN"],
            "positions_closed_today": [p.as_dict() for p in self.positions
                                       if p.state == "CLOSED" and p.signal_date == today],
        })
        return super().status()

    # ── gate helpers ──────────────────────────────────────────────────
    def _live_allowed(self) -> tuple[bool, str]:
        """Mirrors the reference ``_live_allowed``. Returns (ok, why)."""
        if not config.TRADING_ENABLED:
            return False, "app has TRADING_ENABLED off"
        if config.PAPER_TRADE:
            return False, "app is in global PAPER_TRADE mode"
        if not BROKER.is_connected():
            return False, "broker not connected (Account B OAuth needed)"
        return True, ""

    # ── the tick ──────────────────────────────────────────────────────
    def _tick(self) -> None:
        now_ts = time.time()
        with self._lock:
            if (now_ts - self._last_tick_ts) < _RATE_LIMIT_S:
                self.state.extras["last_status"] = "rate_limited"
                return
            self._last_tick_ts = now_ts

        now = _now_ist()
        today = now.date()
        minute_now = _minute_of_day(now)

        # Pull the index OI bias snapshot once per tick.
        snap = api.oi_score_latest(self.cfg.get("index", "NIFTY"))
        self.state.extras["last_snap"] = {
            "score": snap.get("score"),
            "label": snap.get("label"),
            "is_live": snap.get("is_live"),
            "minute": snap.get("minute"),
            "time": snap.get("time"),
        }

        # 1) Manage open positions first — target / stop / score / EOD.
        for pos in list(self.positions):
            if pos.state != "OPEN":
                continue
            try:
                self._manage_open(pos, snap, now, minute_now, today)
            except Exception:
                logger.exception("manage_open failed for %s", pos.symbol)

        # 2) Entry gates — session, window, config, score availability.
        if not self.cfg.get("running"):
            self.state.extras["last_status"] = "paused"
            return
        if now.weekday() >= 5 or minute_now < SESSION_OPEN_MIN or minute_now > SESSION_CLOSE_MIN:
            self.state.extras["last_status"] = "outside_session"
            return
        if minute_now < int(self.cfg["entry_from_min"]) or minute_now > int(self.cfg["entry_cutoff_min"]):
            self.state.extras["last_status"] = "outside_entry_window"
            return
        if not snap.get("available", True):
            self.state.extras["last_status"] = "no_score_available"
            return
        score = snap.get("score")
        if score is None:
            self.state.extras["last_status"] = "no_score"
            return
        snap_minute = snap.get("minute")
        age_min = (minute_now - int(snap_minute)) if snap_minute is not None else 10_000
        if age_min > int(self.cfg["max_signal_age_min"]):
            self.state.extras["last_status"] = f"stale_signal({age_min}m)"
            return
        if not snap.get("is_live", False):
            self.state.extras["last_status"] = "upstream_not_live"
            return
        if float(score) < float(self.cfg["entry_score"]):
            self.state.extras["last_status"] = f"below_entry({score})"
            return

        max_total = int(self.cfg.get("max_open_total") or 10)
        open_total = sum(1 for p in self.positions if p.state == "OPEN")
        if open_total >= max_total:
            self.state.extras["last_status"] = "max_open_reached"
            return

        live_ok, live_why = self._live_allowed()
        opened: list[dict] = []
        for pref in list(self.prefs.values()):
            if not (pref.paper_enabled or pref.live_enabled):
                continue
            if any(p for p in self.positions
                   if p.state == "OPEN"
                   and p.symbol == pref.symbol and p.exchange == pref.exchange):
                continue
            if any(p for p in self.positions
                   if p.symbol == pref.symbol and p.exchange == pref.exchange
                   and p.signal_date == today):
                # mirrors the reference prior_today guard — no churn on a symbol
                continue

            want_live = pref.live_enabled and live_ok
            if want_live:
                res = self._open_live(pref, snap, now, today)
            elif pref.paper_enabled:
                res = self._open_paper(pref, snap, now, today)
            else:
                # live-only pref but gates blocked → skip silently
                continue
            opened.append(res)
            if sum(1 for p in self.positions if p.state == "OPEN") >= max_total:
                break

        self.state.extras["last_status"] = "ticked"
        self.state.extras["last_opened"] = opened
        self.state.extras["live_allowed"] = live_ok
        self.state.extras["live_why"] = live_why

    # ── open / manage / close ─────────────────────────────────────────
    def _ltp(self, symbol: str, exchange: str) -> Optional[float]:
        try:
            return BROKER.ltp(symbol, exchange)
        except Exception as exc:
            logger.debug("ltp(%s) failed: %s", symbol, exc)
            return None

    def _alloc_qty(self, price: float) -> int:
        cap = float(self.cfg.get("capital_per_trade") or 20000)
        return max(1, int(cap // price))

    def _snapshot_cfg(self) -> dict:
        keys = ("capital_per_trade", "target_pct", "stop_pct",
                "entry_score", "exit_score", "squareoff_min",
                "charges_per_trade", "product", "index")
        return {k: self.cfg.get(k) for k in keys}

    def _next_tag(self, prefix: str) -> str:
        self._tag_seq += 1
        return f"{prefix}{int(time.time())}{self._tag_seq:02d}"

    def _normalized_product(self) -> str:
        p = str(self.cfg.get("product") or "MIS").upper()
        return p if p in VALID_PRODUCTS else "MIS"

    def _open_paper(self, pref: SymbolPref, snap: dict,
                    now: datetime, today: date) -> dict:
        price = self._ltp(pref.symbol, pref.exchange)
        if not price or price <= 0:
            return {"symbol": pref.symbol, "ok": False, "why": "no ltp"}
        qty = self._alloc_qty(price)
        pos = Position(
            symbol=pref.symbol, exchange=pref.exchange, side="BUY",
            mode="paper", state="OPEN",
            signal_date=today, signal_minute=int(snap.get("minute") or 0),
            signal_score=snap.get("score"), signal_label=snap.get("label"),
            entry_price=round(price, 2), entry_qty=qty,
            entry_capital=round(price * qty, 2),
            entry_at=now, entry_tag=self._next_tag("EAP"),
            target_price=round(price * (1 + float(self.cfg["target_pct"]) / 100), 2),
            stop_price=round(price * (1 - float(self.cfg["stop_pct"]) / 100), 2),
            config_snapshot=self._snapshot_cfg(),
        )
        self.positions.append(pos)
        logger.info("auto_trade PAPER OPEN %s qty=%d @ %.2f (t=%.2f s=%.2f)",
                    pref.symbol, qty, price, pos.target_price, pos.stop_price)
        return {"symbol": pref.symbol, "ok": True, "mode": "paper",
                "price": price, "qty": qty}

    def _open_live(self, pref: SymbolPref, snap: dict,
                   now: datetime, today: date) -> dict:
        price = self._ltp(pref.symbol, pref.exchange)
        if not price or price <= 0:
            return {"symbol": pref.symbol, "ok": False, "why": "no ltp"}
        qty = self._alloc_qty(price)
        tag = self._next_tag("EAE")
        pos = Position(
            symbol=pref.symbol, exchange=pref.exchange, side="BUY",
            mode="live", state="PENDING",
            signal_date=today, signal_minute=int(snap.get("minute") or 0),
            signal_score=snap.get("score"), signal_label=snap.get("label"),
            entry_price=round(price, 2), entry_qty=qty,
            entry_capital=round(price * qty, 2),
            entry_at=now, entry_tag=tag,
            target_price=round(price * (1 + float(self.cfg["target_pct"]) / 100), 2),
            stop_price=round(price * (1 - float(self.cfg["stop_pct"]) / 100), 2),
            config_snapshot=self._snapshot_cfg(),
        )
        self.positions.append(pos)
        intent = OrderIntent(
            symbol=pref.symbol, exchange=pref.exchange,
            side="BUY", quantity=qty, order_type="MARKET",
            product=self._normalized_product(), tag=tag,
        )
        resp = BROKER.place_order(intent)
        if resp.get("error") or not resp.get("order_id"):
            pos.state = "FAILED"
            pos.note = f"live entry failed: {resp.get('error') or 'no order id'}"
            logger.error("auto_trade LIVE entry FAILED %s: %s", pref.symbol, pos.note)
            return {"symbol": pref.symbol, "ok": False, "why": pos.note}
        pos.entry_order_id = str(resp["order_id"])
        pos.state = "OPEN"
        logger.info("auto_trade LIVE OPEN %s qty=%d @ %.2f tag=%s oid=%s",
                    pref.symbol, qty, price, tag, pos.entry_order_id)
        return {"symbol": pref.symbol, "ok": True, "mode": "live",
                "price": price, "qty": qty, "order_id": pos.entry_order_id}

    def _manage_open(self, pos: Position, snap: dict,
                     now: datetime, minute_now: int, today: date) -> None:
        charges = float(self.cfg.get("charges_per_trade") or 0)
        ltp = self._ltp(pos.symbol, pos.exchange) or pos.entry_price or 0.0

        # 1) EOD squareoff beats every other exit — but only on the same session.
        if minute_now >= int(self.cfg.get("squareoff_min") or 15 * 60 + 15):
            if pos.signal_date == today:
                self._close(pos, ltp, "EOD", now, charges)
                return
        # 2) Hard stop
        if pos.stop_price and ltp <= pos.stop_price:
            self._close(pos, ltp, "STOP", now, charges)
            return
        # 3) Target
        if pos.target_price and ltp >= pos.target_price:
            self._close(pos, ltp, "TARGET", now, charges)
            return
        # 4) Score exit — the market-wide bias collapsed
        score = snap.get("score")
        if score is not None and float(score) < float(self.cfg.get("exit_score") or 12):
            self._close(pos, ltp, "SCORE", now, charges)

    def _close(self, pos: Position, exit_price: float, reason: str,
               now: datetime, charges: float) -> None:
        pos.exit_price = round(float(exit_price), 2)
        pos.exit_at = now
        pos.exit_reason = reason
        if pos.mode == "live" and pos.entry_qty:
            tag = self._next_tag("EAX")
            prod = (pos.config_snapshot or {}).get("product") or "MIS"
            if prod not in VALID_PRODUCTS:
                prod = "MIS"
            intent = OrderIntent(
                symbol=pos.symbol, exchange=pos.exchange,
                side="SELL", quantity=int(pos.entry_qty),
                order_type="MARKET", product=prod, tag=tag,
            )
            resp = BROKER.place_order(intent)
            if resp.get("error") or not resp.get("order_id"):
                pos.note = (f"live exit failed: {resp.get('error') or 'no order id'}"
                            " — marked CLOSED at last known price")
                logger.error("auto_trade LIVE exit FAILED %s: %s", pos.symbol, pos.note)
            else:
                pos.exit_order_id = str(resp["order_id"])
        if pos.entry_price and pos.entry_qty:
            gross = (pos.exit_price - pos.entry_price) * pos.entry_qty
            pos.pnl_gross = round(gross, 2)
            pos.pnl_charges = round(float(charges or 0), 2)
            pos.pnl_net = round(gross - pos.pnl_charges, 2)
            if pos.entry_capital:
                pos.pnl_pct = round(pos.pnl_net / pos.entry_capital * 100.0, 2)
        pos.state = "CLOSED"
        logger.info("auto_trade CLOSE %s @ %.2f reason=%s pnl_net=%s",
                    pos.symbol, pos.exit_price, reason, pos.pnl_net)

    # ── manual square-off (mirrors reference manual_squareoff) ────────
    def manual_squareoff(self, symbol: str, exchange: str = "NSE") -> dict:
        sym, exch = symbol.upper().strip(), exchange.upper().strip()
        pos = next((p for p in self.positions
                    if p.state == "OPEN" and p.symbol == sym and p.exchange == exch), None)
        if pos is None:
            return {"ok": False, "why": "no open position"}
        now = _now_ist()
        ltp = self._ltp(pos.symbol, pos.exchange) or pos.entry_price or 0.0
        self._close(pos, float(ltp), "MANUAL", now,
                    charges=float(self.cfg.get("charges_per_trade") or 0))
        return {"ok": True, "position": pos.as_dict()}


ENGINE = AutoTradeEngine()
