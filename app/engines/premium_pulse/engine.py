"""
Premium Pulse BTST.

At 09:20 one call and one put per index are locked, by premium. Each is bought once if its
premium rises 50%, protected by a stop GTT at half the fill price, and sold at 09:25 on the
next trading day unless the stop (or the optional target) sold it first.

How live orders stay safe:
  * Intent first. The order or GTT row is committed before the request is sent. If the reply
    is lost, the order is found again by its tag and the GTT by its terms, never sent twice.
  * One way out. Every exit goes through ``_work_exit``: the GTT must be confirmed gone and
    earlier sells settled before another sell is sent, for what is still unsold and held.
  * A position is closed only when Zerodha shows it sold, or no longer holds it.
  * A live position without a GTT is watched here every second, the GTT is retried a fixed
    number of times, and then the position is sold.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app import config as settings
from app.broker import Exchange, OrderRequest, OrderSide, ProductType
from app.db.models import OrderHistory
from app.engines import indices as IX
from app.engines.oi_autotrade import contracts as CT
from app.engines.premium_pulse import calendar as CAL
from app.engines.premium_pulse import config as CFG
from app.engines.premium_pulse.costs import charges
from app.engines.premium_pulse.feed import Feed, Price
from app.engines.premium_pulse.models import ACTIVE, PulseGtt, PulseLog, PulseOrder, PulseSelection, PulseTrade

logger = logging.getLogger("premium_pulse")

TICK = 0.05
SIDES = ("CE", "PE")
FINAL = ("COMPLETE", "REJECTED", "CANCELLED", "EXPIRED", "REFUSED", "NOT_SENT")
LOST_ORDER_S = 20           # an order whose reply was lost must show up in the order book by then
LOST_GTT_S = 8
NEW_GTT_S = 15              # a new GTT may take this long to be listed
GTT_FIRE_S = 10             # the GTT's chance to act on a touched stop before we do
GTT_RETRY_S = (1, 2, 5, 10) # waits between GTT attempts; after the last one the position is sold
EXIT_RETRY_S = (2, 5, 10, 20, 30)
PARTIAL_BUY_S = 3
BROKER_CHECK_S = 5          # reconcile a quiet live position this often
CANDLE_GAP_S = 90           # a paper position unwatched for longer is replayed from candles
SPOT_BAND = 0.10            # strikes quoted at 09:20: within 10% of the index


def down(x: float) -> float:
    return max(TICK, round(math.floor(round(x / TICK, 6)) * TICK, 2))


def up(x: float) -> float:
    return round(math.ceil(round(x / TICK, 6)) * TICK, 2)


def _at(day: date, minute: int) -> datetime:
    return datetime(day.year, day.month, day.day, minute // 60, minute % 60)


def _age(now: datetime, then: Optional[datetime]) -> float:
    return (now - then).total_seconds() if then else 0.0


def live_block() -> Optional[str]:
    if settings.PAPER_TRADE:
        return "the app is in paper mode (PAPER_TRADE)"
    if not settings.TRADING_ENABLED:
        return "TRADING_ENABLED is off"
    return None


def _not_sent(exc: Exception) -> bool:
    """True only when the request certainly did nothing at Zerodha."""
    from kiteconnect import exceptions as K
    return isinstance(exc, (RuntimeError, K.InputException, K.PermissionException, K.TokenException))


def _why(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:200] if _not_sent(exc) else type(exc).__name__


def eligible_expiry(expiries, today: date) -> Optional[date]:
    """The nearest listed expiry that can still be held to the next trading day."""
    earliest = CAL.next_trading_day(today)
    return min((e for e in expiries if e >= earliest), default=None)


class Book:
    """Zerodha's positions, orders and GTTs, each read at most once per tick. None = unreadable."""

    def __init__(self, broker):
        self.broker, self._cache = broker, {}

    def _read(self, name, fetch):
        if name not in self._cache:
            try:
                self._cache[name] = fetch()
            except Exception as exc:
                logger.warning("%s unreadable: %s", name, type(exc).__name__)
                self._cache[name] = None
        return self._cache[name]

    def held(self, symbol: str) -> Optional[int]:
        rows = self._read("positions", lambda: self.broker.get_positions("net"))
        if rows is None:
            return None
        return sum(p.quantity for p in rows if p.tradingsymbol == symbol and p.product == "NRML")

    def looks_needed(self, symbol: str) -> int:
        """A row showing zero is clear; a row missing altogether may be a bad reply, so look longer."""
        return 2 if any(p.tradingsymbol == symbol for p in self._cache.get("positions") or []) else 6

    def orders(self) -> Optional[list[dict]]:
        return self._read("orders", lambda: self.broker.get_orders() or [])

    def gtts(self) -> Optional[dict[str, dict]]:
        return self._read("gtts", lambda: {str(g["id"]): g for g in self.broker.get_gtts()})

    def forget(self, name: str) -> None:
        self._cache.pop(name, None)


class Tick:
    """Everything one pass for one user needs."""

    def __init__(self, db, user_id, broker, cfg, now, prices=None):
        self.db, self.user_id, self.broker, self.cfg, self.now = db, user_id, broker, cfg, now
        self.prices: dict[int, Price] = prices or {}
        self.book = Book(broker)

    def price(self, token: int, max_age_s: float = 10) -> Optional[Price]:
        p = self.prices.get(token)
        return p if p and p.fresh(self.now, max_age_s) else None

    def log(self, event: str, t: Optional[PulseTrade] = None, level: str = "info", **detail) -> None:
        self.db.add(PulseLog(user_id=self.user_id, trade_id=t.id if t else None, at=self.now, level=level,
                             event=event, detail=detail))
        logger.log(logging.CRITICAL if level == "alert" else logging.INFO, "user %s%s %s %s", self.user_id,
                   f" #{t.id} {t.tradingsymbol}" if t else "", event, detail)

    def alert(self, t: PulseTrade, why: str) -> None:
        """Shown on the desk and dashboard until resolved or acknowledged. Logged once per change."""
        if t.attention != why:
            t.attention = why
            self.log("ALERT", t, "alert", why=why)


class Engine:
    def __init__(self):
        self._locks: dict[int, threading.Lock] = {}
        self._guard = threading.Lock()
        self.feeds: dict[int, Feed] = {}
        self.status: dict[int, dict] = {}
        self._select_at: dict[int, datetime] = {}
        self._checked_at: dict[int, datetime] = {}      # trade -> last broker reconcile
        self._stop_seen: dict[int, datetime] = {}       # trade -> stop first touched
        self._gone: dict[tuple, int] = {}               # consecutive ticks something was missing at Zerodha
        self._watched_at: dict[int, datetime] = {}      # paper trade -> last live price check
        self._since: dict[tuple, datetime] = {}         # when something was first seen

    def lock(self, user_id: int) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(user_id, threading.Lock())

    def close_feeds(self) -> None:
        for feed in self.feeds.values():
            if feed.socket:
                feed.socket.close()
                feed.socket = None

    # ── one pass ──
    def check(self, db, user_id: int, broker) -> dict:
        now = IX.now_ist()
        if not CAL.market_open(now):
            self.status[user_id] = {"at": now, "note": "market closed"}
            return self.status[user_id]
        lock = self.lock(user_id)
        if not lock.acquire(blocking=False):
            return {"note": "busy"}
        try:
            c = Tick(db, user_id, broker, CFG.load(db, user_id), now)
            errors = []

            def step(name, fn, *args):
                """One failing step never stops the others: an exit must not wait for a broken entry."""
                try:
                    fn(*args)
                    db.commit()
                except Exception as exc:
                    db.rollback()
                    errors.append(f"{name}: {type(exc).__name__}")
                    logger.exception("%s failed for user %s", name, user_id)

            trades = db.query(PulseTrade).filter(PulseTrade.user_id == user_id, PulseTrade.state.in_(ACTIVE)).all()
            watching = self._watching(c)
            feed = self.feeds.setdefault(user_id, Feed())
            c.prices = feed.read(broker, {x.instrument_token: f"{x.exchange}:{x.tradingsymbol}"
                                          for x in [*trades, *watching]})
            for t in trades:
                step(f"position {t.id}", self._manage, c, t)
            step("selection", self._select, c)
            for s in watching:
                step(f"entry {s.index_key} {s.side}", self._maybe_enter, c, s)
            step("GTT cleanup", self._clean_up_gtts, c)
            self.status[user_id] = {"at": now, "errors": errors, "feed": feed.state(), "quotes_error": feed.error}
            return self.status[user_id]
        finally:
            lock.release()

    # ── 09:20 selection ──
    def _select(self, c: Tick) -> None:
        minute = c.now.hour * 60 + c.now.minute
        start = c.cfg["select_at"]
        indices = [ix for ix in CFG.INDICES if c.cfg["indices"][ix]["enabled"]]
        if minute < start:
            if self._waited(("chain", c.user_id, c.now.date(), minute), c.now, 0, once=True):
                for ix in indices:      # the instrument list is large: have it ready before 09:20
                    CT.chain(c.broker, ix, c.now.date())
            return
        S = PulseSelection
        done = {ix for (ix,) in c.db.query(S.index_key).filter(S.user_id == c.user_id, S.trade_date == c.now.date())}
        todo = [ix for ix in indices if ix not in done]
        if not todo:
            return
        late = c.now >= _at(c.now.date(), start) + timedelta(minutes=c.cfg["select_grace_min"], seconds=59)
        if not late and _age(c.now, self._select_at.get(c.user_id)) < 2 and c.user_id in self._select_at:
            return
        self._select_at[c.user_id] = c.now
        for ix in todo:
            if late:
                rows = [S(status="SKIPPED", side=side, reason=(
                    f"No selection was possible at {IX.hhmm(start)}: Zerodha was not connected, "
                    "prices were unavailable, or the index was switched on later.")) for side in SIDES]
            else:
                try:
                    rows = self._pick(c, ix)
                except Exception as exc:
                    logger.warning("selection for %s failed, will retry: %s", ix, type(exc).__name__)
                    continue
                if rows is None:
                    continue
            try:
                for r in rows:
                    r.user_id, r.index_key, r.trade_date, r.selected_at = c.user_id, ix, c.now.date(), c.now
                    c.db.add(r)
                    c.log("LOCKED" if r.status == "LOCKED" else "SKIPPED", index=ix, side=r.side, reason=r.reason,
                          contract=r.tradingsymbol, premium=r.reference_premium, trigger=r.trigger_price)
                c.db.commit()
            except IntegrityError:      # another copy of the app selected first
                c.db.rollback()

    def _pick(self, c: Tick, ix: str) -> Optional[list[PulseSelection]]:
        """Both sides of one index, or None when prices could not be read (try again)."""
        spot = CT.spot(c.broker, ix)
        if not spot:
            return None
        chain = CT.chain(c.broker, ix, c.now.date())
        expiry = eligible_expiry({r["expiry"] for r in chain}, c.now.date())
        near = {f"{r['exchange']}:{r['tradingsymbol']}": r for r in chain
                if r["expiry"] == expiry and abs(r["strike"] - spot) <= spot * SPOT_BAND and r["lot_size"] > 0}
        if not near:
            return [PulseSelection(side=side, status="SKIPPED", reason="No eligible expiry is listed.") for side in SIDES]
        quotes = c.broker.get_quote(list(near)) or {}
        from app.engines.premium_pulse.feed import parse
        priced = []
        for key, r in near.items():
            p = parse(quotes.get(key) or {}, c.now)
            if p and p.fresh(c.now) and p.traded_within(c.now, 60):
                priced.append((r, p.ltp, float((quotes[key]).get("volume") or 0)))
        if not priced:
            return None
        low, high, best = c.cfg["premium_min"], c.cfg["premium_max"], c.cfg["premium_preferred"]
        out = []
        for side in SIDES:
            fits = [(r, ltp, vol) for r, ltp, vol in priced if r["option_type"] == side and low <= ltp <= high]
            if not fits:
                out.append(PulseSelection(side=side, status="SKIPPED",
                                          reason=f"No {side} was trading between {low:g} and {high:g}."))
                continue
            r, ltp, _ = min(fits, key=lambda x: (round(abs(x[1] - best), 2), -x[2], x[1]))
            out.append(PulseSelection(
                side=side, status="LOCKED", tradingsymbol=r["tradingsymbol"], exchange=r["exchange"],
                instrument_token=r["instrument_token"], strike=r["strike"], expiry=expiry, lot_size=r["lot_size"],
                reference_premium=ltp, trigger_price=up(ltp * (1 + c.cfg["trigger_pct"] / 100))))
        return out

    # ── entry ──
    def _watching(self, c: Tick) -> list[PulseSelection]:
        """Locked contracts that may still be bought today."""
        S, T = PulseSelection, PulseTrade
        if c.now >= _at(c.now.date(), c.cfg["entry_until"]):
            return []
        used = {(t.index_key, t.side) for t in c.db.query(T).filter(T.user_id == c.user_id, T.trade_date == c.now.date())
                if not self._may_retry(c, t)}
        return [s for s in c.db.query(S).filter(S.user_id == c.user_id, S.trade_date == c.now.date(), S.status == "LOCKED")
                if (s.index_key, s.side) not in used]

    @staticmethod
    def _may_retry(c: Tick, t: PulseTrade) -> bool:
        """Only when nothing was bought and that is certain."""
        return (t.state == "FAILED" and t.fail_kind in ("REFUSED", "UNFILLED")
                and t.entry_attempts < c.cfg["max_entry_attempts"])

    def _maybe_enter(self, c: Tick, s: PulseSelection) -> None:
        p = c.price(s.instrument_token)
        if p is None or p.ltp < s.trigger_price or not p.traded_within(c.now, 60):
            return
        if s.signal_at is None:
            s.signal_at, s.signal_price = c.now, p.ltp
            c.log("SIGNAL", index=s.index_key, side=s.side, premium=p.ltp, trigger=s.trigger_price)
        ix = c.cfg["indices"][s.index_key]
        if c.cfg["entries_stopped"] or not ix["enabled"]:
            return
        T = PulseTrade
        t = c.db.query(T).filter(T.user_id == c.user_id, T.index_key == s.index_key, T.side == s.side,
                                 T.trade_date == s.trade_date).first()
        if t is not None:
            last = c.db.query(func.max(PulseOrder.placed_at)).filter(PulseOrder.trade_id == t.id).scalar()
            if not self._may_retry(c, t) or _age(c.now, last) < 30:
                return
        blocked = live_block() if ix["mode"] == "live" else None
        if blocked:
            key = (c.user_id, s.index_key, s.side)
            if self._waited((*key, c.now.date()), c.now, 0, once=True):
                c.log("ENTRY_BLOCKED", level="alert", index=s.index_key, side=s.side, why=blocked)
            return
        if t is None:
            t = T(user_id=c.user_id, index_key=s.index_key, side=s.side, trade_date=s.trade_date,
                  entry_attempts=0, gtt_failures=0, created_at=c.now)
            c.db.add(t)
        t.mode, t.state, t.fail_kind, t.attention = ix["mode"], "ENTRY_PENDING", None, None
        for f in ("tradingsymbol", "exchange", "instrument_token", "strike", "expiry", "lot_size",
                  "reference_premium", "trigger_price"):
            setattr(t, f, getattr(s, f))
        t.lots, t.qty = ix["lots"], ix["lots"] * s.lot_size
        t.stop_pct = c.cfg["stop_pct"]
        t.target_pct = c.cfg["target_pct"] if c.cfg["target_on"] else None
        t.exit_mode = c.cfg["exit_mode"] if c.cfg["target_on"] else "next_day"
        t.entry_attempts += 1
        try:
            c.db.flush()                # the unique constraint decides if two copies of the app race
        except IntegrityError:
            c.db.rollback()
            return
        if t.mode == "paper":
            price = up((p.ask or p.ltp) * (1 + c.cfg["paper_slippage_pct"] / 100))
            self._paper_order(c, t, "ENTRY", price)
            self._bought(c, t, price, t.qty)
            c.db.add(PulseGtt(trade_id=t.id, seq=1, gtt_id=f"PAPER{t.id}", kind="oco" if t.target_price else "single",
                              stop_price=t.stop_price, target_price=t.target_price, qty=t.qty, status="SIMULATED",
                              placed_at=c.now))
            self._watched_at[t.id] = c.now
            return
        self._send(c, t, "ENTRY", t.qty, f"PPB{t.id}A{t.entry_attempts}")

    def _send(self, c: Tick, t: PulseTrade, purpose: str, qty: int, tag: str) -> None:
        row = PulseOrder(user_id=c.user_id, trade_id=t.id, purpose=purpose, tag=tag, qty=qty, filled=0,
                         status="SENDING", placed_at=c.now)
        c.db.add(row)
        c.log("ORDER_INTENT", t, purpose=purpose, qty=qty, tag=tag)
        try:
            c.db.commit()               # from here on the tag finds the order, whatever happens
        except IntegrityError:
            c.db.rollback()             # another copy of the app is already sending this one
            return
        side = OrderSide.BUY if purpose == "ENTRY" else OrderSide.SELL
        try:
            row.order_id = c.broker.place_order(OrderRequest(
                t.tradingsymbol, Exchange(t.exchange), side, qty, product=ProductType.NRML, tag=tag)).order_id
            row.status = "OPEN"
            c.log("ORDER_SENT", t, purpose=purpose, order_id=row.order_id)
        except Exception as exc:
            row.message = _why(exc)
            if _not_sent(exc):
                row.status = "REFUSED"
            c.log("ORDER_ERROR", t, "alert", purpose=purpose, why=row.message, known_not_sent=_not_sent(exc))
        c.book.forget("orders")
        c.db.commit()

    def _bought(self, c: Tick, t: PulseTrade, price: float, qty: int) -> None:
        t.entry_price, t.qty, t.entry_time, t.state = round(price, 2), qty, c.now, "OPEN"
        t.stop_price = down(price * (1 - t.stop_pct / 100))
        t.target_price = up(price * (1 + t.target_pct / 100)) if t.target_pct else None
        expiry_exit = _at(t.expiry, c.cfg["expiry_exit_at"])
        next_day = _at(CAL.next_trading_day(t.trade_date), c.cfg["exit_at"])
        t.exit_due = expiry_exit if t.exit_mode == "hold" else min(next_day, expiry_exit)
        t.ltp, t.ltp_at = t.entry_price, c.now
        c.log("BOUGHT", t, price=t.entry_price, qty=qty, stop=t.stop_price, target=t.target_price,
              exit_due=t.exit_due.isoformat(), mode=t.mode)

    # ── managing one position ──
    def _manage(self, c: Tick, t: PulseTrade) -> None:
        p = c.price(t.instrument_token)
        seen_at = t.ltp_at
        if p:
            t.ltp, t.ltp_at = p.ltp, p.received
            if t.attention and t.attention.startswith("No live premium"):
                t.attention = None
        elif t.state != "ENTRY_PENDING" and t.mode == "live" and _age(c.now, t.ltp_at) > 60 \
                and c.now >= _at(c.now.date(), IX.SESSION_OPEN_MIN + 2):
            c.alert(t, "No live premium for over a minute. The GTT at Zerodha is the only protection until prices return.")
        if t.mode == "paper":
            self._manage_paper(c, t, p, seen_at)
        elif t.state == "ENTRY_PENDING":
            self._settle_entry(c, t, p)
        elif t.state == "OPEN":
            self._manage_live(c, t, p)
        else:
            self._work_exit(c, t)

    def _rows(self, c: Tick, t: PulseTrade, *purposes: str) -> list[PulseOrder]:
        c.db.flush()
        return (c.db.query(PulseOrder).filter(PulseOrder.trade_id == t.id, PulseOrder.purpose.in_(purposes))
                  .order_by(PulseOrder.id).all())

    def _sync(self, c: Tick, rows: list[PulseOrder]) -> bool:
        """Bring unfinished order rows up to date. False when Zerodha could not be read."""
        rows = [r for r in rows if r.status not in FINAL]
        if not rows:
            return True
        book = c.book.orders()
        if book is None:
            return False
        for r in rows:
            o = next((o for o in book if (str(o["order_id"]) == r.order_id if r.order_id else o.get("tag") == r.tag)), None)
            if o is not None:
                r.order_id = str(o["order_id"])
                r.filled, r.avg_price = int(o.get("filled_quantity") or 0), float(o.get("average_price") or 0) or None
                r.limit_price, r.message = float(o.get("price") or 0) or None, o.get("status_message") or r.message
                r.status = o["status"] if o["status"] in FINAL else "OPEN"
                continue
            # Zerodha lists only today's orders; older ones may be in our own archive.
            if r.placed_at.date() < c.now.date() or (r.order_id and _age(c.now, r.placed_at) > 60):
                match = OrderHistory.order_id == r.order_id if r.order_id else OrderHistory.tag == r.tag
                old = c.db.query(OrderHistory).filter(OrderHistory.user_id == c.user_id, match).first()
                if old:
                    r.order_id, r.filled, r.avg_price = old.order_id, old.filled_quantity or 0, old.average_price or None
                r.status = "COMPLETE" if r.filled >= r.qty else "EXPIRED"
            elif not r.order_id and _age(c.now, r.placed_at) > LOST_ORDER_S:
                r.status, r.message = "NOT_SENT", "never reached Zerodha"
        return True

    def _cancel(self, c: Tick, t: PulseTrade, r: PulseOrder) -> None:
        if not r.order_id or (r.cancel_at and _age(c.now, r.cancel_at) < 5):
            return
        r.cancel_at = c.now
        c.log("CANCEL", t, order_id=r.order_id, filled=r.filled)
        try:
            c.broker.cancel_order(r.order_id)
        except Exception as exc:
            r.message = f"cancel: {type(exc).__name__}"

    def _settle_entry(self, c: Tick, t: PulseTrade, p: Optional[Price]) -> None:
        rows = self._rows(c, t, "ENTRY")
        if not self._sync(c, rows):
            c.alert(t, "Zerodha's order list cannot be read: the buy is not confirmed.")
            return
        r = rows[-1] if rows else None
        if r is None or r.status in FINAL:
            if r is not None and r.filled:
                t.attention = None
                self._bought(c, t, r.avg_price or t.trigger_price, r.filled)
                if t.exit_reason:       # emergency exit was pressed while the buy was working
                    self._begin_exit(c, t, t.exit_reason)
                    self._work_exit(c, t)
                else:
                    self._protect(c, t, p)
                return
            t.state = "FAILED"
            t.fail_kind = ("REFUSED" if r is not None and r.status in ("REFUSED", "REJECTED")
                           else "UNFILLED" if r is not None and r.status == "CANCELLED" else "LOST")
            why = (r.message if r is not None else None) or t.fail_kind.lower()
            if t.exit_reason:
                t.entry_attempts = 99   # the user wanted out: do not buy again
            c.log("ENTRY_FAILED", t, "alert", kind=t.fail_kind, why=why)
            if t.fail_kind == "LOST":
                c.alert(t, f"The buy could not be confirmed ({why}). Check Kite for {t.tradingsymbol}: "
                           "if it is held there, it has no stop from this desk.")
            else:
                t.attention = None
            return
        waited = _age(c.now, r.placed_at)
        if t.exit_reason or waited >= c.cfg["fill_timeout_s"] or (r.filled and waited >= PARTIAL_BUY_S):
            self._cancel(c, t, r)
        if waited > 60:
            c.alert(t, f"The buy is still open after a minute, {r.filled} of {r.qty} filled. Cancelling keeps failing.")

    def _begin_exit(self, c: Tick, t: PulseTrade, reason: str) -> None:
        t.state, t.exit_reason = "EXITING", reason
        self._stop_seen.pop(t.id, None)
        c.log("EXIT_STARTED", t, reason=reason, premium=t.ltp)

    def _manage_live(self, c: Tick, t: PulseTrade, p: Optional[Price]) -> None:
        if t.expiry < c.now.date():
            state, g = self._gtt_state(c, t)
            if state == "triggered":        # it was sold in time, while the desk was offline
                self._begin_exit(c, t, self._leg(g, t))
                self._work_exit(c, t)
                return
            held = c.book.held(t.tradingsymbol)
            if state == "unknown" or held is None:
                return
            if held == 0:
                self._closed(c, t, t.ltp or 0, 0, reason="EXPIRED")
                c.alert(t, "The contract expired while the desk was offline. The exit price is only the last one seen.")
            else:
                c.alert(t, "The contract is past its expiry but Zerodha still lists it. Check the account.")
            return
        if c.now >= t.exit_due:
            self._begin_exit(c, t, "EXPIRY" if t.exit_due.date() == t.expiry and t.exit_mode == "hold" else "SCHEDULED")
            self._work_exit(c, t)
            return
        stop_hit = p is not None and p.ltp <= t.stop_price
        if stop_hit:
            self._stop_seen.setdefault(t.id, c.now)
        else:
            self._stop_seen.pop(t.id, None)
        target_hit = p is not None and t.target_price is not None and p.ltp >= t.target_price
        g = self._gtt(c, t)
        if g and g.status == "ACTIVE" and not stop_hit and not target_hit and t.id in self._checked_at \
                and _age(c.now, self._checked_at[t.id]) < BROKER_CHECK_S:
            return
        self._checked_at[t.id] = c.now
        state, g = self._gtt_state(c, t)
        if state == "unknown":
            if stop_hit:
                c.alert(t, "The stop is breached and its GTT cannot be confirmed. Check Kite now.")
            return
        if state == "triggered":
            self._begin_exit(c, t, self._leg(g, t))
            self._work_exit(c, t)
            return
        held = c.book.held(t.tradingsymbol)
        if _age(c.now, t.entry_time) < 30:
            held = None                 # positions may lag behind the fill
        if held is not None and self._missing(("held", t.id), held <= 0, c.book.looks_needed(t.tradingsymbol)):
            self._closed(c, t, t.ltp or 0, 0, reason="EXTERNAL")
            c.alert(t, "Zerodha no longer holds this position: it was closed outside the desk. "
                       "The exit price is the last one seen.")
            return
        if state == "active":
            if stop_hit and _age(c.now, self._stop_seen[t.id]) >= GTT_FIRE_S:
                self._begin_exit(c, t, "STOP")
                self._work_exit(c, t)
            elif held is not None and self._missing(("short", t.id), 0 < held < t.qty):
                # part was sold by hand; a GTT for more than is held would sell short
                c.log("QTY_REDUCED", t, "alert", was=t.qty, held=held)
                if self._drop_gtt(c, t):
                    if g.status == "TRIGGERED":
                        self._begin_exit(c, t, self._leg(g, t))
                        self._work_exit(c, t)
                        return
                    t.qty = held
                    self._protect(c, t, p)
                    c.alert(t, f"Part of this position was sold outside the desk. Now managing {held}.")
            elif not stop_hit and t.attention and not t.attention.startswith("Part of"):
                t.attention = None      # everything checks out again
            return
        self._protect(c, t, p)

    def _missing(self, key: tuple, now_missing: bool, looks: int = 2) -> bool:
        """True after several looks in a row, so one odd reply from Zerodha decides nothing."""
        self._gone[key] = self._gone.get(key, 0) + 1 if now_missing else 0
        return self._gone[key] >= looks

    # ── the GTT ──
    def _gtt(self, c: Tick, t: PulseTrade) -> Optional[PulseGtt]:
        c.db.flush()
        return (c.db.query(PulseGtt).filter(PulseGtt.trade_id == t.id, PulseGtt.status.in_(("PLACING", "ACTIVE")))
                  .order_by(PulseGtt.seq.desc()).first())

    @staticmethod
    def _leg(g: PulseGtt, t: PulseTrade) -> str:
        return g.message if g.message in ("STOP", "TARGET") else "STOP"

    def _protect(self, c: Tick, t: PulseTrade, p: Optional[Price]) -> None:
        """Place the missing GTT. Out of attempts: sell, rather than hold without a stop."""
        if p and p.ltp <= t.stop_price or p and t.target_price and p.ltp >= t.target_price:
            self._begin_exit(c, t, "STOP" if p.ltp <= t.stop_price else "TARGET")
            self._work_exit(c, t)
            return
        blocked = live_block()
        if blocked:
            c.alert(t, f"This live position has no GTT and {blocked}, so the desk cannot protect it. Act in Kite.")
            return
        if t.gtt_failures > len(GTT_RETRY_S):
            self._begin_exit(c, t, "NO_STOP")
            c.alert(t, "The stop GTT could not be placed, so the position is being sold.")
            self._work_exit(c, t)
            return
        if t.gtt_retry_at and c.now < t.gtt_retry_at:
            return
        if c.book.gtts() is None:       # without the list, a second GTT could be placed
            self._gtt_failed(c, t, "GTT list unreadable")
            return
        seq = (c.db.query(func.max(PulseGtt.seq)).filter(PulseGtt.trade_id == t.id).scalar() or 0) + 1
        g = PulseGtt(trade_id=t.id, seq=seq, kind="oco" if t.target_price else "single", stop_price=t.stop_price,
                     target_price=t.target_price, qty=t.qty, status="PLACING", placed_at=c.now)
        c.db.add(g)
        try:
            c.db.commit()
        except IntegrityError:
            c.db.rollback()
            return
        limit = down(t.stop_price * (1 - c.cfg["stop_limit_pct"] / 100))
        last = p.ltp if p else t.entry_price
        try:
            if t.target_price:
                g.gtt_id = c.broker.place_oco_gtt(
                    tradingsymbol=t.tradingsymbol, exchange=t.exchange, stop=(t.stop_price, limit),
                    target=(t.target_price, t.target_price), last_price=last, quantity=t.qty)
            else:
                g.gtt_id = c.broker.place_gtt(
                    tradingsymbol=t.tradingsymbol, exchange=t.exchange, trigger_price=t.stop_price, price=limit,
                    last_price=last, quantity=t.qty, side="SELL")
            self._gtt_on(c, t, g)
        except Exception as exc:
            g.message = _why(exc)
            if _not_sent(exc):
                g.status, g.ended_at = "FAILED", c.now
                self._gtt_failed(c, t, g.message)
            else:
                c.alert(t, f"The stop GTT is not confirmed yet ({g.message}).")
        c.book.forget("gtts")
        c.db.commit()

    def _gtt_on(self, c: Tick, t: PulseTrade, g: PulseGtt) -> None:
        g.status, g.message = "ACTIVE", None
        t.gtt_failures, t.gtt_retry_at = 0, None
        if t.attention and "GTT" in t.attention:
            t.attention = None
        c.log("GTT_PLACED", t, gtt_id=g.gtt_id, kind=g.kind, stop=g.stop_price, target=g.target_price, qty=g.qty)

    def _gtt_failed(self, c: Tick, t: PulseTrade, why: str) -> None:
        t.gtt_failures += 1
        t.gtt_retry_at = c.now + timedelta(seconds=GTT_RETRY_S[min(t.gtt_failures, len(GTT_RETRY_S)) - 1])
        c.alert(t, f"The stop GTT could not be placed ({why}). Attempt {t.gtt_failures} of {len(GTT_RETRY_S) + 1}; "
                   "the desk is watching the stop itself.")

    def _gtt_state(self, c: Tick, t: PulseTrade) -> tuple[str, Optional[PulseGtt]]:
        """none | active | triggered | unknown, with the row brought up to date."""
        g = self._gtt(c, t)
        if g is None:
            return "none", None
        listed = c.book.gtts()
        if listed is None:
            return "unknown", g
        if g.status == "PLACING":
            raw = next((x for x in listed.values() if self._same_gtt(c, x, t, g)), None)
            if raw is None:
                if _age(c.now, g.placed_at) <= LOST_GTT_S:
                    return "unknown", g
                g.status, g.ended_at = "FAILED", c.now
                self._gtt_failed(c, t, g.message or "no reply")
                return "none", None
            g.gtt_id = str(raw["id"])
            self._gtt_on(c, t, g)
        raw = listed.get(g.gtt_id)
        status = str((raw or {}).get("status") or "").lower()
        if status == "active":
            self._gone.pop(("gtt", g.id), None)
            return "active", g
        if status == "triggered":
            return self._fired(c, t, g, raw)
        if raw is None and _age(c.now, g.placed_at) < NEW_GTT_S:
            return "active", g
        if raw is None and not self._missing(("gtt", g.id), True):
            return "unknown", g
        g.status, g.ended_at, g.message = "GONE", c.now, status or "not listed"
        c.log("GTT_GONE", t, "alert" if t.state == "OPEN" else "info", gtt_id=g.gtt_id, status=g.message)
        return "none", None

    def _same_gtt(self, c: Tick, raw: dict, t: PulseTrade, g: PulseGtt) -> bool:
        cond, orders = raw.get("condition") or {}, raw.get("orders") or []
        want = [g.stop_price] + ([g.target_price] if g.target_price else [])
        return (cond.get("tradingsymbol") == t.tradingsymbol and raw.get("status") in ("active", "triggered")
                and [round(float(v), 2) for v in cond.get("trigger_values") or []] == want
                and all(o.get("transaction_type") == "SELL" and o.get("quantity") == g.qty for o in orders)
                and not c.db.query(PulseGtt.id).filter(PulseGtt.gtt_id == str(raw["id"])).first())

    def _fired(self, c: Tick, t: PulseTrade, g: PulseGtt, raw: dict) -> tuple[str, PulseGtt]:
        """The GTT triggered. That is not a sale: adopt the order it sent and see it through."""
        order_id, leg, reason = None, None, None
        for i, o in enumerate(raw.get("orders") or []):
            result = (o.get("result") or {}).get("order_result") or {}
            if result:
                leg = "TARGET" if g.kind == "oco" and i == 1 else "STOP"
                order_id, reason = result.get("order_id"), result.get("rejection_reason")
        if not order_id and not reason and not self._waited(("fired", g.id), c.now, NEW_GTT_S):
            return "unknown", g
        if leg is None:
            leg = "TARGET" if t.target_price and t.ltp and t.ltp >= t.target_price else "STOP"
        g.status, g.ended_at, g.message = "TRIGGERED", c.now, leg
        c.log("GTT_TRIGGERED", t, gtt_id=g.gtt_id, leg=leg, order_id=order_id, reason=reason)
        if order_id:
            c.db.add(PulseOrder(user_id=c.user_id, trade_id=t.id, purpose="GTT", tag=f"PPG{t.id}G{g.seq}",
                                order_id=str(order_id), qty=g.qty, filled=0, status="OPEN", placed_at=c.now))
        else:
            c.alert(t, f"The GTT triggered but no order was placed ({reason or 'no reason given'}). Selling directly.")
        return "triggered", g

    def _waited(self, key: tuple, now: datetime, seconds: float, once: bool = False) -> bool:
        """Has it been this long since the first call with this key? ``once``: true only the first time."""
        if once and key in self._since:
            return False
        return _age(now, self._since.setdefault(key, now)) >= seconds

    def _drop_gtt(self, c: Tick, t: PulseTrade) -> bool:
        """Cancel the GTT and see that it is gone. False: it may still fire, so nothing may be sold."""
        state, g = self._gtt_state(c, t)
        if state == "active":
            try:
                c.broker.delete_gtt(g.gtt_id)
            except Exception as exc:
                logger.warning("GTT %s delete: %s", g.gtt_id, type(exc).__name__)
            c.book.forget("gtts")
            c.book.forget("positions")
            listed = c.book.gtts()
            raw = (listed or {}).get(g.gtt_id)
            if listed is not None and str((raw or {}).get("status") or "").lower() not in ("active", "triggered"):
                g.status, g.ended_at = "CANCELLED", c.now
                c.log("GTT_CANCELLED", t, gtt_id=g.gtt_id)
                return True
            state, g = self._gtt_state(c, t)
        return state in ("none", "triggered")

    def _clean_up_gtts(self, c: Tick) -> None:
        """A GTT left behind by a finished trade could open a short position: remove it."""
        rows = (c.db.query(PulseTrade).join(PulseGtt, PulseGtt.trade_id == PulseTrade.id)
                  .filter(PulseTrade.user_id == c.user_id, PulseTrade.mode == "live", PulseTrade.state == "CLOSED",
                          PulseGtt.status.in_(("PLACING", "ACTIVE"))).all())
        for t in rows:
            if t.id in self._checked_at and _age(c.now, self._checked_at[t.id]) < BROKER_CHECK_S:
                continue
            self._checked_at[t.id] = c.now
            if not self._drop_gtt(c, t):
                c.alert(t, "This trade is closed but its GTT is not confirmed cancelled. Delete it in Kite.")
                continue
            late = self._rows(c, t, "GTT")
            if late and late[-1].status not in FINAL:
                self._sync(c, late)
                self._cancel(c, t, late[-1])
                c.alert(t, "The GTT fired after this trade was closed. Check Kite for an unwanted sell order.")
            elif t.attention and "GTT is not confirmed" in t.attention:
                t.attention = None

    # ── every live exit ──
    def _work_exit(self, c: Tick, t: PulseTrade) -> None:
        if not CAL.market_open(c.now):
            return
        blocked = live_block()
        if blocked:                     # leave the GTT alone: it is the only thing that can still sell
            c.alert(t, f"An exit is due but {blocked}. Sell it in Kite or switch live orders back on.")
            return
        if not self._drop_gtt(c, t):
            c.alert(t, "The exit is waiting: the GTT is not confirmed cancelled, and selling now could sell twice.")
            return
        held = c.book.held(t.tradingsymbol)     # read before the orders, so a fill in between is never sold again
        rows = self._rows(c, t, "GTT", "EXIT")
        if held is None or not self._sync(c, rows):
            c.alert(t, "The exit is waiting: Zerodha's positions or orders cannot be read.")
            return
        sold = sum(r.filled for r in rows)
        if sold >= t.qty:
            self._sold(c, t, rows)
            return
        working = [r for r in rows if r.status not in FINAL]
        if working:
            p = c.price(t.instrument_token)
            for r in working:
                waited = _age(c.now, r.placed_at)
                behind = p and r.limit_price and p.ltp < r.limit_price      # the market fell through the limit
                if waited >= 10 or (behind and waited >= 3):
                    self._cancel(c, t, r)
                if waited > 45:
                    c.alert(t, f"A sell order is still open after {waited:.0f} s and is not cancelling. Check Kite.")
            return
        left = min(t.qty - sold, held)
        if self._missing(("exit", t.id), left <= 0, c.book.looks_needed(t.tradingsymbol)):
            self._sold(c, t, rows)
            c.alert(t, f"Zerodha holds none of the remaining {t.qty - sold}, but the desk saw no sale. "
                       "That part of the exit price is an estimate.")
            return
        if left <= 0:
            return
        own = [r for r in rows if r.purpose == "EXIT"]
        tries = [r for r in own if r.placed_at.date() == c.now.date()]
        if tries:
            if _age(c.now, tries[-1].placed_at) < EXIT_RETRY_S[min(len(tries), len(EXIT_RETRY_S)) - 1]:
                return
            if len(tries) >= 3:
                c.alert(t, f"Not sold after {len(tries)} tries ({tries[-1].message or tries[-1].status.lower()}). "
                           f"{left} still held; still trying. Consider selling in Kite.")
        self._send(c, t, "EXIT", left, f"PPX{t.id}N{len(own) + 1}")

    def _sold(self, c: Tick, t: PulseTrade, rows: list[PulseOrder]) -> None:
        filled = [r for r in rows if r.filled]
        sold = sum(r.filled for r in filled)
        value = sum(r.filled * (r.avg_price or 0) for r in filled)
        rest = max(0, t.qty - sold)
        guess = t.stop_price if t.exit_reason == "STOP" else t.target_price if t.exit_reason == "TARGET" else t.ltp
        t.attention = None
        self._closed(c, t, (value + rest * (guess or t.ltp or 0)) / t.qty, len(filled))

    def _closed(self, c: Tick, t: PulseTrade, price: float, sells: int, reason: Optional[str] = None,
                when: Optional[datetime] = None) -> None:
        buys = c.db.query(func.count(PulseOrder.id)).filter(
            PulseOrder.trade_id == t.id, PulseOrder.purpose == "ENTRY", PulseOrder.filled > 0).scalar()
        t.state, t.exit_reason = "CLOSED", reason or t.exit_reason
        t.exit_price, t.exit_time = round(price, 2), when or c.now
        t.gross_pnl = round((price - t.entry_price) * t.qty, 2)
        t.charges = charges(t.exchange, t.entry_price * t.qty, price * t.qty, buys + sells)
        t.net_pnl = round(t.gross_pnl - t.charges, 2)
        for memory in (self._stop_seen, self._watched_at, self._checked_at):
            memory.pop(t.id, None)
        c.log("CLOSED", t, reason=t.exit_reason, price=t.exit_price, qty=t.qty, gross=t.gross_pnl, net=t.net_pnl)

    # ── paper ──
    def _paper_order(self, c: Tick, t: PulseTrade, purpose: str, price: float, at: Optional[datetime] = None) -> None:
        tag = f"PPB{t.id}A{t.entry_attempts}" if purpose == "ENTRY" else f"PPX{t.id}N1"
        c.db.add(PulseOrder(user_id=c.user_id, trade_id=t.id, purpose=purpose, tag=tag, order_id=f"PAPER{tag}", qty=t.qty,
                            filled=t.qty, avg_price=price, limit_price=price, status="COMPLETE", placed_at=at or c.now))
        c.db.flush()

    def _manage_paper(self, c: Tick, t: PulseTrade, p: Optional[Price], seen_at: Optional[datetime]) -> None:
        slip = 1 - c.cfg["paper_slippage_pct"] / 100
        if t.state == "EXITING":
            if p:
                self._paper_close(c, t, down((p.bid or p.ltp) * slip), t.exit_reason)
            return
        since = self._watched_at.get(t.id)
        if since is None or _age(c.now, since) > CANDLE_GAP_S:
            if not self._replay(c, t, since or seen_at or t.entry_time, slip):
                return                  # candles unavailable: try again rather than skip a stop
            if t.state == "CLOSED":
                return
        if t.expiry < c.now.date():
            self._paper_close(c, t, t.ltp or TICK, "EXPIRED")
            c.alert(t, "This contract expired while the desk was offline. The exit price is only the last one seen.")
            return
        if p is None:
            return
        self._watched_at[t.id] = c.now
        reason = self._paper_reason(t, p.ltp, p.ltp, c.now)
        if reason:
            fill = down((p.bid or p.ltp) * slip)
            self._paper_close(c, t, max(fill, t.target_price) if reason == "TARGET" else fill, reason)

    @staticmethod
    def _paper_reason(t: PulseTrade, low: float, high: float, now: datetime) -> Optional[str]:
        if low <= t.stop_price:
            return "STOP"
        if t.target_price and high >= t.target_price:
            return "TARGET"
        if now >= t.exit_due:
            return "EXPIRY" if t.exit_mode == "hold" else "SCHEDULED"
        return None

    def _replay(self, c: Tick, t: PulseTrade, since: datetime, slip: float) -> bool:
        """What would have happened while nobody was watching, minute by minute. When one candle
        touches both the stop and the target, the stop is assumed."""
        start = since.replace(second=0, microsecond=0) + timedelta(minutes=1)
        try:
            candles = c.broker.get_historical_data(t.instrument_token, start, c.now, "minute") or []
        except Exception as exc:
            logger.warning("candles for paper #%s failed: %s", t.id, type(exc).__name__)
            if not self._waited(("candles", t.id), c.now, 120):
                return False
            c.alert(t, "Candles were unavailable, so a stop or target touched while the desk was offline may be missed.")
            candles = []
        self._since.pop(("candles", t.id), None)
        for k in candles:
            at = k["date"].replace(tzinfo=None)
            if at < start or at.date() > t.expiry:
                continue
            o = float(k["open"])
            reason = ("STOP" if o <= t.stop_price else "SCHEDULED" if at >= t.exit_due and t.exit_mode != "hold"
                      else self._paper_reason(t, float(k["low"]), float(k["high"]), at))
            if reason:
                price = {"STOP": min(o, t.stop_price) * slip, "TARGET": max(o, t.target_price or 0)}.get(reason, o * slip)
                self._paper_close(c, t, down(price), reason, at)
                return True
        self._watched_at[t.id] = c.now
        return True

    def _paper_close(self, c: Tick, t: PulseTrade, price: float, reason: str, at: Optional[datetime] = None) -> None:
        self._paper_order(c, t, "EXIT", price, at)
        c.db.query(PulseGtt).filter(PulseGtt.trade_id == t.id).update({"status": "CANCELLED", "ended_at": at or c.now})
        self._closed(c, t, price, 1, reason, at)

    # ── the emergency exit button ──
    def request_exit(self, db, user_id: int, trade_id: Optional[int]) -> int:
        """Marks positions for sale; the next tick sells them. ``None`` means all of them."""
        now = IX.now_ist()
        if not CAL.market_open(now):
            raise ValueError("The market is closed. Nothing was changed and existing GTTs stay in place.")
        lock = self.lock(user_id)
        if not lock.acquire(timeout=15):
            raise ValueError("The engine is busy. Try again.")
        try:
            T = PulseTrade
            q = db.query(T).filter(T.user_id == user_id, T.state.in_(("ENTRY_PENDING", "OPEN")))
            trades = (q.filter(T.id == trade_id) if trade_id else q).all()
            if trade_id and not trades:
                raise ValueError("That position is not open, or is already being sold.")
            c = Tick(db, user_id, None, {}, now)
            for t in trades:
                if t.state == "OPEN":
                    self._begin_exit(c, t, "MANUAL")
                else:
                    t.exit_reason = "MANUAL"
                    c.log("EXIT_REQUESTED", t)
            db.commit()
            return len(trades)
        finally:
            lock.release()


ENGINE = Engine()
