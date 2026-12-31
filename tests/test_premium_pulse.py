"""Premium Pulse on a fake clock and a fake Zerodha that behaves like the real one: limit orders fill
only when the market reaches them, a fired GTT sends a limit order, and orders are forgotten overnight."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from kiteconnect import exceptions as K

from app import config
from app.broker import Broker
from app.db import models
from app.db.models import OrderHistory
from app.engines import indices as IX
from app.engines.oi_autotrade import contracts as CT
from app.engines.premium_pulse import calendar as CAL
from app.engines.premium_pulse import config as CFG
from app.engines.premium_pulse import view
from app.engines.premium_pulse.costs import charges
from app.engines.premium_pulse.engine import Engine, eligible_expiry
from app.engines.premium_pulse.models import PulseGtt, PulseLog, PulseOrder, PulseSelection, PulseTrade

MON, TUE, WED = date(2027, 1, 4), date(2027, 1, 5), date(2027, 1, 6)
EXPIRIES = {"NIFTY": [TUE, date(2027, 1, 12), date(2027, 1, 28)], "SENSEX": [date(2027, 1, 7), date(2027, 1, 14)]}
SPOTS = {"NSE:NIFTY 50": 25000.0, "BSE:SENSEX": 82000.0}
CE, PE = "NIFTY{:%d%b}25200CE", "NIFTY{:%d%b}24800PE"


class Kite:
    VARIETY_REGULAR, GTT_TYPE_OCO, GTT_TYPE_SINGLE = "regular", "two-leg", "single"

    def __init__(self, clock):
        self.clock = clock
        self.premiums, self.book, self.gtt, self.held, self.calls = {}, [], [], {}, []
        self.fail: dict = {}            # method -> exception to raise
        self.quiet = False              # quotes exist but nothing trades
        self.fill = None                # None: normal; a number: fill only that many of the next order
        self.lose_reply = set()         # methods that work but whose answer never arrives
        self.gtt_works = True
        self.seq = 0

    def _call(self, name):
        self.calls.append(name)
        if name in self.fail:
            raise self.fail[name]

    def instruments(self, exchange):
        name, step, lot = {"NFO": ("NIFTY", 50, 65), "BFO": ("SENSEX", 100, 20)}[exchange]
        centre = SPOTS["NSE:NIFTY 50" if name == "NIFTY" else "BSE:SENSEX"]
        out = []
        for e in EXPIRIES[name]:
            for t in ("CE", "PE"):
                for i in range(-10, 11):
                    k = int(centre + i * step)
                    out.append({"name": name, "instrument_type": t, "expiry": e, "strike": float(k), "lot_size": lot,
                                "tradingsymbol": f"{name}{e:%d%b}{k}{t}", "instrument_token": len(out) + (0 if name == "NIFTY" else 5000)})
        return out

    def premium(self, symbol):
        """Out of the money by 200 points costs 60.5; every 50 further takes off 10."""
        if symbol in self.premiums:
            return self.premiums[symbol]
        strike, call = int(symbol[-7:-2]), symbol.endswith("CE")
        centre, step = (25000, 50) if symbol.startswith("NIFTY") else (82000, 100)
        return max(5.0, 100.5 - 10 * (strike - centre) / step * (1 if call else -1))

    def quote(self, keys):
        self._call("quote")
        now = self.clock()
        out = {}
        for k in keys:
            px = SPOTS.get(k) or self.premium(k.split(":")[1])
            out[k] = {"last_price": px, "last_trade_time": now - timedelta(days=1 if self.quiet else 0), "volume": 10,
                      "depth": {"buy": [{"price": round(px - .1, 2)}], "sell": [{"price": round(px + .1, 2)}]}}
        return out

    ltp = quote

    def place_order(self, **o):
        self._call("place_order")
        self.seq += 1
        row = {**o, "order_id": f"Z{self.seq}", "status": "OPEN", "filled_quantity": 0, "average_price": 0,
               "status_message": None}
        self.book.append(row)
        self.match()
        if "place_order" in self.lose_reply:
            raise TimeoutError("reply lost")
        return row["order_id"]

    def match(self):
        for o in self.book:
            px, buy = self.premium(o["tradingsymbol"]), o["transaction_type"] == "BUY"
            if o["status"] != "OPEN" or (o["price"] < px if buy else o["price"] > px):
                continue
            n = o["quantity"] - o["filled_quantity"]
            if self.fill is not None:
                n = min(n, self.fill)
                self.fill = 0
            if n:
                o["average_price"], o["filled_quantity"] = px, o["filled_quantity"] + n
                self.held[o["tradingsymbol"]] = self.held.get(o["tradingsymbol"], 0) + (n if buy else -n)
            if o["filled_quantity"] == o["quantity"]:
                o["status"] = "COMPLETE"

    def orders(self):
        self._call("orders")
        return [dict(o) for o in self.book]

    def cancel_order(self, variety, order_id):
        self._call("cancel_order")
        next(o for o in self.book if o["order_id"] == order_id)["status"] = "CANCELLED"

    def positions(self):
        self._call("positions")
        return {"net": [{"tradingsymbol": s, "exchange": "NFO", "quantity": q, "average_price": 0, "pnl": 0,
                         "product": "NRML"} for s, q in self.held.items()]}

    def place_gtt(self, **g):
        self._call("place_gtt")
        self.seq += 1
        assert all(o["transaction_type"] == "SELL" and o["order_type"] == "LIMIT" for o in g["orders"])
        self.gtt.append({"id": self.seq, "status": "active", "orders": g["orders"],
                         "condition": {"tradingsymbol": g["tradingsymbol"], "trigger_values": g["trigger_values"]}})
        if "place_gtt" in self.lose_reply:
            raise TimeoutError("reply lost")
        return {"trigger_id": self.seq}

    def get_gtts(self):
        self._call("get_gtts")
        return self.gtt

    def delete_gtt(self, trigger_id):
        self._call("delete_gtt")
        next(g for g in self.gtt if str(g["id"]) == str(trigger_id))["status"] = "deleted"

    def historical_data(self, token, start, end, interval, **_):
        self._call("historical_data")
        return [c for c in getattr(self, "candles", []) if start <= c["date"] <= end]

    def move(self, symbol, price):
        """The market moves: resting orders fill, GTTs fire."""
        self.premiums[symbol] = price
        self.match()
        for g in self.gtt:
            if g["status"] != "active" or g["condition"]["tradingsymbol"] != symbol or not self.gtt_works:
                continue
            values = g["condition"]["trigger_values"]
            leg = 0 if price <= values[0] else 1 if len(values) > 1 and price >= values[1] else None
            if leg is None:
                continue
            g["status"] = "triggered"
            o = g["orders"][leg]
            self.seq += 1
            self.book.append({**o, "tradingsymbol": symbol, "order_id": f"Z{self.seq}", "status": "OPEN", "tag": None,
                              "filled_quantity": 0, "average_price": 0, "status_message": None})
            g["orders"][leg] = {**o, "result": {"order_result": {"status": "success", "order_id": f"Z{self.seq}", "rejection_reason": ""}}}
            self.match()


class World:
    def __init__(self, db):
        self.db, self.now, self.engine = db, datetime(2027, 1, 4, 9, 15), Engine()
        self.kite = Kite(lambda: self.now)

    def at(self, clock, day=None):
        h, m, *s = map(int, clock.split(":"))
        d = day or self.now.date()
        if d != self.now.date():
            self.kite.book = []             # Zerodha lists today's orders only
        self.now = datetime(d.year, d.month, d.day, h, m, *s)
        for f in self.engine.feeds.values():
            f._rest_at = 0
        out = self.engine.check(self.db, 1, Broker(self.kite))
        assert not out.get("errors"), out
        return self

    def run(self, seconds):
        """Tick every second, like the real loop."""
        for _ in range(seconds):
            self.now += timedelta(seconds=1)
            self.at(f"{self.now:%H:%M:%S}")
        return self

    def restart(self):
        self.engine = Engine()
        self.db.expire_all()

    def config(self, **updates):
        CFG.save(self.db, 1, updates)

    def trade(self, side="CE", **kw):
        return self.db.query(PulseTrade).filter_by(side=side, index_key="NIFTY", **kw).one()

    def orders(self, side):
        return [o for o in self.kite.book if o["transaction_type"] == side]

    def gtts(self, status="active"):
        return [g for g in self.kite.gtt if g["status"] == status]

    def events(self):
        return [r.event for r in self.db.query(PulseLog).order_by(PulseLog.id)]


@pytest.fixture
def w(db, monkeypatch):
    world = World(db)
    monkeypatch.setattr(IX, "now_ist", lambda: world.now)
    from app import broker
    broker._instruments.clear()
    CT._cache.clear()
    CFG.save(db, 1, {"indices": {"SENSEX": {"enabled": False}}, "paper_slippage_pct": 0})
    return world


@pytest.fixture
def live(monkeypatch, w):
    monkeypatch.setattr(config, "PAPER_TRADE", False)
    monkeypatch.setattr(config, "TRADING_ENABLED", True)
    w.config(indices={"NIFTY": {"mode": "live"}})
    return w


ce, pe = CE.format(TUE), PE.format(TUE)


def bought(w):
    """09:20 selection, then the call reaches its trigger."""
    w.at("9:20")
    w.kite.move(ce, 90.75)
    w.at("9:40").run(2)
    return w.trade()


# ── settings ──
def test_defaults_are_paper_and_the_stop_cannot_be_removed(db):
    cfg = CFG.load(db, 1)
    assert {i["mode"] for i in cfg["indices"].values()} == {"paper"}
    assert (cfg["select_at"], cfg["exit_at"], cfg["premium_preferred"], cfg["stop_pct"]) == (560, 565, 62.5, 50)
    for bad in ({"stop_pct": 0}, {"stop_pct": None}, {"stop_pct": float("nan")}, {"stop_on": False}, {"premium_min": 70},
                {"entry_until": 557}, {"indices": {"NIFTY": {"lots": 0}}}, {"indices": {"NIFTY": {"lots": 1.5}}},
                {"indices": {"BANKNIFTY": {"lots": 1}}}, {"exit_mode": "never"}, {"target_on": "yes"}):
        with pytest.raises(ValueError):
            CFG.save(db, 1, bad)
    assert CFG.load(db, 1) == cfg


# ── selection ──
def test_selection_picks_the_premium_closest_to_the_preferred_one_and_locks_it(db, w):
    w.config(indices={"SENSEX": {"enabled": True}})
    w.at("9:19:59")
    assert db.query(PulseSelection).count() == 0
    w.kite.premiums["NIFTY05Jan25150CE"] = 64.0      # 1.5 away beats 2.0 away
    w.at("9:20:00")
    rows = {(s.index_key, s.side): s for s in db.query(PulseSelection)}
    assert len(rows) == 4 and {s.status for s in rows.values()} == {"LOCKED"}
    s = rows["NIFTY", "CE"]
    assert (s.tradingsymbol, s.reference_premium, s.trigger_price, s.lot_size) == ("NIFTY05Jan25150CE", 64, 96, 65)
    assert rows["NIFTY", "PE"].tradingsymbol == pe
    assert (rows["SENSEX", "CE"].exchange, rows["SENSEX", "CE"].expiry) == ("BFO", date(2027, 1, 7))
    w.kite.premiums = {s.tradingsymbol: 20.0, ce: 62.5}
    w.restart()
    w.at("9:21").at("11:00")
    assert db.query(PulseSelection).count() == 4
    assert db.query(PulseSelection).filter_by(index_key="NIFTY", side="CE").one().tradingsymbol == "NIFTY05Jan25150CE"


def test_a_side_without_an_eligible_premium_is_skipped_on_its_own(db, w):
    for k in range(24500, 25550, 50):
        w.kite.premiums[f"NIFTY05Jan{k}CE"] = 54.95 if k % 100 else 75.05
    w.at("9:20")
    got = {s.side: s.status for s in db.query(PulseSelection)}
    assert got == {"CE": "SKIPPED", "PE": "LOCKED"}


@pytest.mark.parametrize("edge", [55.0, 75.0])
def test_the_premium_range_includes_its_ends(db, w, edge):
    for k in range(24500, 25550, 50):
        w.kite.premiums[f"NIFTY05Jan{k}CE"] = 10.0
    w.kite.premiums[ce] = edge
    w.at("9:20")
    assert db.query(PulseSelection).filter_by(side="CE").one().reference_premium == edge


def test_selection_retries_unreadable_prices_then_gives_up_for_the_day(db, w):
    w.kite.fail["quote"] = K.NetworkException("429")
    w.at("9:20")
    assert db.query(PulseSelection).count() == 0
    del w.kite.fail["quote"]
    w.at("9:20:03")
    assert db.query(PulseSelection).filter_by(status="LOCKED").count() == 2
    db.query(PulseSelection).delete()
    db.commit()
    w.at("9:40")            # e.g. Zerodha was connected late: 09:40 premiums are not 09:20 premiums
    assert {s.status for s in db.query(PulseSelection)} == {"SKIPPED"}


def test_stale_prices_select_nothing(db, w):
    w.kite.quiet = True
    w.at("9:20").at("9:21")
    assert db.query(PulseSelection).count() == 0


# ── expiry and holidays ──
def test_expiry_rolls_from_listed_dates_not_weekdays():
    nifty, sensex = EXPIRIES["NIFTY"], EXPIRIES["SENSEX"]
    assert eligible_expiry(nifty, MON) == TUE
    assert eligible_expiry(nifty, TUE) == date(2027, 1, 12), "never buy on expiry day what must be held overnight"
    assert eligible_expiry(sensex, WED) == date(2027, 1, 7)
    assert eligible_expiry(sensex, date(2027, 1, 7)) == date(2027, 1, 14)
    # Tuesday 26 January is a holiday, so that week's contract expires on Monday the 25th
    assert eligible_expiry([date(2027, 1, 25), date(2027, 2, 2)], date(2027, 1, 22)) == date(2027, 1, 25)
    assert eligible_expiry([date(2027, 1, 25), date(2027, 2, 2)], date(2027, 1, 25)) == date(2027, 2, 2)


def test_next_trading_day_skips_weekends_and_holidays():
    assert CAL.next_trading_day(date(2027, 1, 8)) == date(2027, 1, 11)
    assert CAL.next_trading_day(date(2027, 1, 25)) == date(2027, 1, 27)
    assert CAL.next_trading_day(date(2027, 4, 13)) == date(2027, 4, 16)
    assert CAL.warning(date(2027, 5, 1)) is None and "2028" in CAL.warning(date(2027, 12, 31))


def test_nothing_happens_on_a_holiday(db, w):
    w.at("9:20", date(2027, 1, 26))
    assert w.kite.calls == [] and db.query(PulseSelection).count() == 0


def test_exit_after_a_holiday_weekend(db, w, monkeypatch):
    monkeypatch.setitem(EXPIRIES, "NIFTY", [date(2027, 2, 2)])
    w.at("9:20", date(2027, 1, 25))
    sym = CE.format(date(2027, 2, 2))
    w.kite.move(sym, 95)
    w.at("10:00")
    assert w.trade().exit_due == datetime(2027, 1, 27, 9, 25)
    w.at("9:25", date(2027, 1, 26))
    assert w.trade().state == "OPEN"
    w.at("9:24", date(2027, 1, 27))
    assert w.trade().state == "OPEN"
    w.at("9:25")
    assert (w.trade().state, w.trade().exit_reason) == ("CLOSED", "SCHEDULED")


# ── entry ──
def test_entry_needs_the_trigger_and_happens_once(db, w):
    w.at("9:20")
    w.kite.move(ce, 90.70)
    w.at("9:40")
    assert db.query(PulseTrade).count() == 0
    w.kite.move(ce, 90.75)
    w.at("9:41")
    t = w.trade()
    assert (t.state, t.mode, t.entry_price, t.stop_price, t.target_price) == ("OPEN", "paper", 90.85, 45.4, None)
    w.kite.move(ce, 40)
    w.at("9:50")
    assert (t.state, t.exit_reason) == ("CLOSED", "STOP")
    w.kite.move(ce, 200)
    w.at("10:00").run(5)
    assert db.query(PulseTrade).count() == 1, "no same-side re-entry"
    w.kite.move(pe, 95)
    w.at("10:05")
    assert w.trade("PE").state == "OPEN"


def test_no_entry_after_the_cutoff_or_when_entries_are_stopped(db, w):
    w.at("9:20")
    w.kite.move(ce, 95)
    w.config(entries_stopped=True)
    w.at("9:40")
    assert db.query(PulseTrade).count() == 0
    w.config(entries_stopped=False)
    w.at("15:15")
    assert db.query(PulseTrade).count() == 0


def test_a_stale_price_never_buys(db, w):
    w.at("9:20")
    w.kite.move(ce, 95)
    w.kite.quiet = True
    w.at("9:40")
    assert db.query(PulseTrade).count() == 0


# ── paper isolation ──
def test_paper_never_touches_an_order_endpoint(db, live):
    """Even when the app itself is allowed to trade live."""
    w = live
    w.config(indices={"NIFTY": {"mode": "paper"}}, target_on=True, target_pct=50)
    t = bought(w)
    w.config(indices={"NIFTY": {"mode": "live"}})       # must not touch the open paper position
    w.kite.move(ce, 160)
    w.at("9:45")
    assert (t.state, t.mode, t.exit_reason) == ("CLOSED", "paper", "TARGET") and t.exit_price >= t.target_price
    assert not {"place_order", "place_gtt", "delete_gtt", "cancel_order"} & set(w.kite.calls)


def test_a_live_position_stays_live_after_switching_to_paper(db, live):
    t = bought(live)
    live.config(indices={"NIFTY": {"mode": "paper"}})
    live.at("9:25", TUE).run(3)
    assert (t.mode, t.state) == ("live", "CLOSED") and live.kite.held[ce] == 0


def test_live_is_refused_not_downgraded_when_the_app_is_in_paper_mode(db, w):
    w.config(indices={"NIFTY": {"mode": "live"}})
    w.at("9:20")
    w.kite.move(ce, 95)
    w.at("9:40").run(5)
    assert db.query(PulseTrade).count() == 0 and "place_order" not in w.kite.calls
    assert w.events().count("ENTRY_BLOCKED") == 1


def test_paper_slippage_costs_and_overnight_gap(db, w):
    w.config(paper_slippage_pct=1)
    t = bought(w)
    assert t.entry_price == 91.8            # ask 90.85 + 1%, rounded up to a tick
    w.kite.move(ce, 30)                     # opens far below the 45.90 stop
    w.at("9:15", TUE)
    assert (t.state, t.exit_reason, t.exit_price) == ("CLOSED", "STOP", 29.6)
    assert t.gross_pnl == round((29.6 - 91.8) * 65, 2)
    assert t.charges == charges("NFO", 91.8 * 65, 29.6 * 65, 2) and t.net_pnl == round(t.gross_pnl - t.charges, 2)


def test_charges_by_hand():
    # turnover 10,000: brokerage 40, transaction 3.553, SEBI 0.01, GST 7.84134, STT 7.5, stamp 0.15
    assert charges("NFO", 5000, 5000, 2) == 59.05


@pytest.mark.parametrize("candles,reason,price,when", [
    ([("9:15", 80, 82, 78), ("9:18", 60, 61, 40), ("9:25", 90, 91, 89)], "STOP", 45.4, "9:18"),
    ([("9:15", 30, 82, 28)], "STOP", 30, "9:15"),
    ([("9:15", 80, 82, 78), ("9:25", 88, 91, 20)], "SCHEDULED", 88, "9:25"),
])
def test_paper_replays_what_it_missed_while_offline(db, w, candles, reason, price, when):
    t = bought(w)
    w.kite.candles = [{"date": datetime(2027, 1, 5, *map(int, c[0].split(":"))), "open": c[1], "high": c[2], "low": c[3]}
                      for c in candles]
    w.kite.premiums[ce] = 120
    w.restart()
    w.at("11:00", TUE)
    assert (t.state, t.exit_reason, t.exit_price) == ("CLOSED", reason, price)
    assert f"{t.exit_time:%H:%M}".lstrip("0") == when


# ── live entry and protection ──
def test_live_entry_is_protected_by_a_stop_gtt_at_half_the_fill(db, live):
    t = bought(live)
    [buy] = live.orders("BUY")
    assert (buy["product"], buy["quantity"], buy["tag"]) == ("NRML", 65, f"PPB{t.id}A1") and buy["tag"].isalnum()
    [g] = live.gtts()
    assert t.stop_price == 45.35 and g["condition"]["trigger_values"] == [45.35]
    assert g["orders"][0]["quantity"] == 65 and g["orders"][0]["price"] == 40.8
    row = db.query(PulseGtt).one()
    assert (row.status, row.gtt_id, row.kind) == ("ACTIVE", str(g["id"]), "single")
    live.run(60)
    assert len(live.orders("BUY")) == 1 and len(live.kite.gtt) == 1


def test_a_lost_reply_to_the_buy_is_recovered_not_repeated(db, live):
    live.kite.lose_reply = {"place_order"}
    live.at("9:20")
    live.kite.move(ce, 90.75)
    live.at("9:40")
    live.restart()
    live.run(3)
    assert live.trade().state == "OPEN" and len(live.orders("BUY")) == 1 and len(live.gtts()) == 1


def test_a_buy_that_never_reached_zerodha_is_reported_and_not_repeated(db, live):
    live.kite.fail["place_order"] = TimeoutError()
    live.at("9:20")
    live.kite.move(ce, 90.75)
    live.at("9:40").run(25)
    t = live.trade()
    assert (t.state, t.fail_kind) == ("FAILED", "LOST") and "Check Kite" in t.attention
    live.kite.fail.clear()
    live.run(60)
    assert live.kite.held == {}


def test_a_refused_buy_is_tried_again_a_limited_number_of_times(db, live):
    live.kite.fail["place_order"] = K.InputException("margin")
    live.at("9:20")
    live.kite.move(ce, 90.75)
    live.at("9:40").run(200)
    assert live.trade().state == "FAILED" and live.trade().entry_attempts == 2
    assert live.kite.calls.count("place_order") == 2


def test_a_partly_filled_buy_is_cut_off_and_protected_for_what_was_bought(db, live):
    live.kite.fill = 25
    live.at("9:20")
    live.kite.move(ce, 90.75)
    live.kite.fill = 25
    live.at("9:40").run(6)
    t = live.trade()
    assert (t.state, t.qty) == ("OPEN", 25)
    assert live.orders("BUY")[0]["status"] == "CANCELLED"
    assert live.gtts()[0]["orders"][0]["quantity"] == 25


def test_the_database_refuses_a_second_trade_and_a_reused_tag(db, live):
    from sqlalchemy.exc import IntegrityError
    t = bought(live)
    copy = {c.name: getattr(t, c.name) for c in t.__table__.columns if c.name not in ("id", "version")}
    db.add(PulseTrade(**copy))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.add(PulseOrder(user_id=1, trade_id=t.id, purpose="ENTRY", tag=f"PPB{t.id}A1", qty=1, status="SENDING", placed_at=live.now))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_a_lost_reply_to_the_gtt_is_adopted(db, live):
    live.kite.lose_reply = {"place_gtt"}
    t = bought(live)
    live.run(15)
    assert len(live.kite.gtt) == 1 and db.query(PulseGtt).one().status == "ACTIVE" and t.attention is None


def test_without_a_gtt_the_position_is_sold_after_bounded_retries(db, live):
    live.kite.fail["place_gtt"] = K.InputException("limit reached")
    t = bought(live)
    assert t.state == "OPEN" and "GTT could not be placed" in t.attention
    live.run(40)
    assert live.kite.calls.count("place_gtt") == 5
    assert (t.state, t.exit_reason) == ("CLOSED", "NO_STOP") and live.kite.held[ce] == 0


def test_the_stop_works_while_the_gtt_is_missing(db, live):
    live.kite.fail["place_gtt"] = K.InputException("no")
    t = bought(live)
    live.kite.move(ce, 44)
    live.run(3)
    assert (t.state, t.exit_reason) == ("CLOSED", "STOP") and live.kite.held[ce] == 0


def test_a_deleted_gtt_is_replaced(db, live):
    bought(live)
    live.kite.gtt[0]["status"] = "deleted"
    live.run(10)
    assert len(live.gtts()) == 1 and live.trade().state == "OPEN"


# ── live exits ──
def test_the_gtt_fires_and_the_real_fill_is_booked(db, live):
    t = bought(live)
    live.kite.move(ce, 45)
    live.run(3)
    assert (t.state, t.exit_reason, t.exit_price) == ("CLOSED", "STOP", 45)
    assert len(live.orders("SELL")) == 1 and live.kite.held[ce] == 0
    assert view.order_tags(db, 1)[live.orders("SELL")[0]["order_id"]].startswith("PPG")


def test_gap_down_through_the_gtt_limit_is_sold_at_once_the_next_morning(db, live):
    t = bought(live)
    live.now = datetime(2027, 1, 5, 9, 14)
    live.kite.book = []
    live.kite.move(ce, 30)                              # the GTT's limit is 40.80: its order just rests
    [stuck] = live.orders("SELL")
    assert stuck["status"] == "OPEN"
    live.at("9:15").run(8)
    assert stuck["status"] == "CANCELLED"
    assert (t.state, t.exit_reason, t.exit_price) == ("CLOSED", "STOP", 30)
    assert live.kite.held[ce] == 0 and live.now < datetime(2027, 1, 5, 9, 25)


def test_a_partly_filled_gtt_order_leaves_only_the_rest_to_sell(db, live):
    t = bought(live)
    live.kite.fill = 40
    live.kite.move(ce, 45)
    live.run(3)
    live.kite.premiums[ce] = 35
    live.kite.fill = None
    live.run(10)
    sells = live.orders("SELL")
    assert [(o["filled_quantity"], o["quantity"]) for o in sells] == [(40, 65), (25, 25)]
    assert t.state == "CLOSED" and t.exit_price == round((40 * 45 + 25 * 35) / 65, 2) and live.kite.held[ce] == 0


def test_a_gtt_that_does_not_act_is_replaced_by_a_sale(db, live):
    t = bought(live)
    live.kite.gtt_works = False
    live.kite.move(ce, 44)
    live.run(5)
    assert t.state == "OPEN", "the GTT gets its chance first"
    live.run(10)
    assert (t.state, t.exit_reason) == ("CLOSED", "STOP") and live.gtts() == [] and live.kite.held[ce] == 0


def test_target_off_carries_overnight_and_sells_at_0925_after_a_restart(db, live):
    t = bought(live)
    live.kite.move(ce, 400)
    live.run(20)
    assert t.state == "OPEN" and t.target_price is None
    live.restart()
    live.at("9:24:59", TUE)
    assert t.state == "OPEN" and len(live.gtts()) == 1
    live.at("9:25:00").run(2)
    assert (t.state, t.exit_reason, t.exit_price) == ("CLOSED", "SCHEDULED", 400)
    assert live.gtts() == [] and live.kite.held[ce] == 0 and t.net_pnl == round((400 - 90.75) * 65 - t.charges, 2)


def test_target_on_uses_one_oco_gtt(db, live):
    live.config(target_on=True, target_pct=40)
    t = bought(live)
    [g] = live.gtts()
    assert g["condition"]["trigger_values"] == [45.35, 127.05] == [t.stop_price, t.target_price]
    live.kite.move(ce, 128)
    live.run(3)
    assert (t.state, t.exit_reason, t.exit_price) == ("CLOSED", "TARGET", 128) and live.kite.held[ce] == 0


def test_target_on_hold_mode_passes_0925_but_never_expiry(db, live, monkeypatch):
    monkeypatch.setitem(EXPIRIES, "NIFTY", [WED])
    live.config(target_on=True, target_pct=300, exit_mode="hold")
    live.at("9:20")
    sym = CE.format(WED)
    live.kite.move(sym, 90.75)
    live.at("9:40").run(2)
    t = live.trade()
    live.at("9:30", TUE).at("15:29")
    assert t.state == "OPEN" and len(live.gtts()) == 1
    live.at("15:14", WED)
    assert t.state == "OPEN"
    live.at("15:15").run(2)
    assert (t.state, t.exit_reason) == ("CLOSED", "EXPIRY") and live.kite.held[sym] == 0


def test_hold_mode_without_a_target_still_exits_the_next_day(db, live):
    live.config(exit_mode="hold")
    assert bought(live).exit_due == datetime(2027, 1, 5, 9, 25)


def test_yesterdays_position_does_not_block_todays_selection(db, live):
    bought(live)
    live.at("9:20", TUE)
    today = db.query(PulseSelection).filter_by(trade_date=TUE, side="CE").one()
    assert today.expiry == date(2027, 1, 12) and live.trade().state == "OPEN"


def test_an_exit_is_retried_slowly_until_sold_and_never_doubled(db, live):
    t = bought(live)
    live.at("9:24", TUE)
    live.kite.fail["place_order"] = K.InputException("RMS")
    live.at("9:25").run(60)
    assert t.state == "EXITING" and 3 <= live.kite.calls.count("place_order") - 1 <= 7
    assert "Not sold" in t.attention and live.kite.held[ce] == 65
    live.kite.fail.clear()
    live.kite.lose_reply = {"place_order"}
    live.run(60)
    assert t.state == "CLOSED" and len(live.orders("SELL")) == 1 and live.kite.held[ce] == 0


def test_nothing_is_sold_while_the_gtt_may_still_fire(db, live):
    t = bought(live)
    live.kite.fail["delete_gtt"] = TimeoutError()
    live.at("9:25", TUE).run(20)
    assert t.state == "EXITING" and live.orders("SELL") == [] and "GTT" in t.attention
    live.kite.fail.clear()
    live.run(3)
    assert t.state == "CLOSED" and live.kite.held[ce] == 0


def test_the_gtt_firing_during_the_scheduled_exit_sells_once(db, live):
    t = bought(live)
    live.at("9:24", TUE)
    real = live.kite.delete_gtt

    def fires_first(trigger_id):
        live.kite.move(ce, 45)
        raise K.InputException("already triggered")
    live.kite.delete_gtt = fires_first
    live.at("9:25").run(3)
    live.kite.delete_gtt = real
    assert t.state == "CLOSED" and len(live.orders("SELL")) == 1 and live.kite.held[ce] == 0


def test_unreadable_zerodha_never_leads_to_a_sale_or_a_second_gtt(db, live):
    t = bought(live)
    for name in ("orders", "positions", "get_gtts"):
        live.kite.fail[name] = K.NetworkException("down")
    live.run(30)
    assert t.state == "OPEN"
    live.at("9:25", TUE).run(10)
    assert t.state == "EXITING" and live.orders("SELL") == [] and len(live.kite.gtt) == 1
    live.kite.fail.clear()
    live.run(3)
    assert t.state == "CLOSED" and live.kite.held[ce] == 0


def test_closed_by_hand_in_kite_removes_the_gtt(db, live):
    t = bought(live)
    live.run(40)
    live.kite.held[ce] = 0
    live.run(20)
    assert (t.state, t.exit_reason) == ("CLOSED", "EXTERNAL") and live.gtts() == [] and live.orders("SELL") == []


def test_an_empty_positions_reply_does_not_close_anything(db, live):
    t = bought(live)
    live.run(40)
    held, live.kite.held = live.kite.held, {}
    live.run(12)
    live.kite.held = held
    live.run(20)
    assert t.state == "OPEN" and len(live.gtts()) == 1


def test_partly_closed_by_hand_shrinks_the_gtt(db, live):
    t = bought(live)
    live.run(40)
    live.kite.held[ce] = 30
    live.run(20)
    [g] = live.gtts()
    assert t.qty == 30 and g["orders"][0]["quantity"] == 30


def test_live_orders_switched_off_leave_the_gtt_in_place(db, live, monkeypatch):
    t = bought(live)
    monkeypatch.setattr(config, "PAPER_TRADE", True)
    live.at("9:25", TUE).run(5)
    assert len(live.gtts()) == 1 and live.orders("SELL") == [] and "exit is due" in t.attention


def test_gtt_filled_while_the_app_was_down_all_day(db, live):
    t = bought(live)
    live.now = datetime(2027, 1, 5, 10, 0)
    live.kite.book = []
    live.kite.move(ce, 45)
    oid = live.orders("SELL")[0]["order_id"]
    db.add(OrderHistory(user_id=1, order_id=oid, order_date=TUE, tradingsymbol=ce, transaction_type="SELL",
                        quantity=65, filled_quantity=65, average_price=44.6))
    db.commit()
    live.restart()
    del live.kite.held[ce]                              # settled: no longer listed on Wednesday
    live.at("9:15", WED).run(70)
    assert (t.state, t.exit_reason, t.exit_price) == ("CLOSED", "STOP", 44.6)


# ── emergency controls ──
def test_emergency_exit_and_entry_stop(db, live):
    t = bought(live)
    live.config(entries_stopped=True)
    live.kite.move(pe, 95)
    live.run(5)
    assert db.query(PulseTrade).count() == 1
    assert live.engine.request_exit(db, 1, None) == 1
    live.run(3)
    assert (t.state, t.exit_reason) == ("CLOSED", "MANUAL") and live.kite.held[ce] == 0 and live.gtts() == []
    live.now = datetime(2027, 1, 4, 16, 0)
    with pytest.raises(ValueError):
        live.engine.request_exit(db, 1, t.id)


def test_emergency_exit_while_the_buy_is_still_filling(db, live):
    live.at("9:20")
    live.kite.move(ce, 90.75)
    live.kite.fill = 10
    live.at("9:40")
    live.engine.request_exit(db, 1, live.trade().id)
    live.kite.fill = None
    live.run(4)
    assert live.trade().state == "CLOSED" and live.kite.held[ce] == 0 and live.gtts() == []


def test_desk_view_and_users_are_separate(db, live):
    t = bought(live)
    d = view.desk(db, 1)
    [p] = d["positions"]
    assert (p["id"], p["unrealised"], p["gtts"][0]["status"]) == (t.id, 0, "ACTIVE")
    row = next(s for s in d["sides"] if (s["index"], s["side"]) == ("NIFTY", "CE"))
    assert (row["status"], row["change_pct"]) == ("Holding", 50.0) and d["next_exit"] == "2027-01-05T09:25:00"
    assert any("not connected" in a for a in d["alerts"])
    assert view.desk(db, 2)["positions"] == [] and view.history(db, 2, 10)["trades"] == []


# ── routes ──
def test_routes_guard_live_mode(db, w, monkeypatch):
    from fastapi.testclient import TestClient
    from app import auth
    from app.db import get_db
    from app.server import app
    app.dependency_overrides.update({auth.signed_in: lambda: db.get(models.User, 1), get_db: lambda: db})
    try:
        db.get(models.User, 1).status, db.get(models.User, 1).access = "approved", ["trading"]
        db.commit()
        http, base = TestClient(app), "/api/index-strategy/premium-pulse"
        assert http.post(f"{base}/config", json={"updates": {"indices": {"NIFTY": {"mode": "live"}}}}).status_code == 422
        assert http.post(f"{base}/config", json={"updates": {"stop_pct": 0}}).status_code == 422
        assert http.post(f"{base}/config", json={"updates": {"indices": 5}}).status_code == 422
        go = {"index": "NIFTY", "mode": "live", "confirm": "NIFTY"}
        assert http.post(f"{base}/mode", json=go).status_code == 409
        monkeypatch.setattr(config, "PAPER_TRADE", False)
        monkeypatch.setattr(config, "TRADING_ENABLED", True)
        assert http.post(f"{base}/mode", json={**go, "confirm": ""}).status_code == 422
        r = http.post(f"{base}/mode", json=go).json()["config"]["indices"]
        assert (r["NIFTY"]["mode"], r["SENSEX"]["mode"]) == ("live", "paper")
        assert http.post(f"{base}/entries", json={"stopped": True}).json()["config"]["entries_stopped"] is True
        assert http.post(f"{base}/exit", json={}).status_code == 422
        assert http.get(f"{base}/desk").status_code == 200 and http.get(f"{base}/log").json()["log"]
        assert http.get("/api/engines/status").json()["engines"][-1]["name"] == "Premium Pulse"
    finally:
        app.dependency_overrides.clear()
