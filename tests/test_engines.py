"""Whole trading days for the three engines, on a fake clock and a fake Zerodha."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from app import config
from app.broker import Broker, Exchange, OrderRequest, OrderSide
from app.db.models import OIAutoPosition, OIBiasTick
from app.engines import bias_tape, runner
from app.engines import indices as IX
from app.engines.gap_score_orb import config as ORB_CFG
from app.engines.gap_score_orb import engine as orb
from app.engines.gap_score_orb.models import GsoSession, GsoTrade
from app.engines.oi_autotrade import config as AUTO_CFG
from app.engines.oi_autotrade import contracts
from app.engines.oi_autotrade import engine as auto
from app.engines.scalper import config as SCALP_CFG
from app.engines.scalper import engine as scalper
from app.engines.scalper.models import ScalperTrade

DAY = date(2026, 12, 30)
SPOT = 25000.0


class Kite:
    VARIETY_REGULAR, GTT_TYPE_OCO, GTT_TYPE_SINGLE = "regular", "two-leg", "single"

    def __init__(self):
        self.spot, self.premium = SPOT, 100.0
        self.sent, self.gtts, self.held = [], [], {}
        self.next_status = "COMPLETE"

    def quote(self, keys):
        return {k: {"last_price": self.spot if k.split(":")[0] in ("NSE", "BSE") else self.premium,
                    "instrument_token": 1} for k in keys}

    ltp = quote

    def instruments(self, exchange):
        names = {"NFO": ("NIFTY", "BANKNIFTY"), "BFO": ("SENSEX",)}[exchange]
        return [{"name": n, "instrument_type": t, "expiry": date(2027, 1, 5), "strike": float(k), "lot_size": 65,
                 "tradingsymbol": f"{n}{k}{t}", "instrument_token": k}
                for n in names for t in ("CE", "PE") for k in range(24500, 25550, 50)]

    def historical_data(self, token, start, end, interval, **_):
        day = start.date()
        close = 24950.0 if day < DAY else SPOT
        return [{"date": datetime(day.year, day.month, day.day) + timedelta(minutes=m), "open": close,
                 "high": close + 10, "low": close - 10, "close": close} for m in range(555, 931)]

    def place_order(self, **o):
        o = {**o, "order_id": str(len(self.sent) + 1), "status": self.next_status}
        done = o["status"] == "COMPLETE"
        o.update(filled_quantity=o["quantity"] if done else 0, average_price=self.premium if done else 0)
        if done:
            sign = 1 if o["transaction_type"] == "BUY" else -1
            self.held[o["tradingsymbol"]] = self.held.get(o["tradingsymbol"], 0) + sign * o["quantity"]
        self.sent.append(o)
        return o["order_id"]

    def orders(self):
        return self.sent

    def positions(self):
        return {"net": [{"tradingsymbol": s, "exchange": "NFO", "quantity": q, "average_price": 100, "pnl": 0,
                         "product": "NRML"} for s, q in self.held.items()]}

    def place_gtt(self, **g):
        self.gtts.append({"id": len(self.gtts) + 1, "status": "active", **g})
        return {"trigger_id": len(self.gtts)}

    def get_gtts(self):
        return self.gtts


@pytest.fixture
def world(db, monkeypatch):
    """w.run(engine_tick, "10:05") moves the clock and runs one tick."""
    class World:
        kite = Kite()
        now = datetime(2026, 12, 30, 9, 15)

        def run(self, tick, hhmm):
            h, m = map(int, hhmm.split(":"))
            self.now = datetime(2026, 12, 30, h, m)
            for limiter in (auto._last_tick, auto._paper_candle_at, auto._paper_scanned_to, scalper._last_minute,
                            scalper._user_last_check, orb._last_tick):
                limiter.clear()
            return tick(db, 1, Broker(self.kite))

        def score(self, hhmm, value, index="NIFTY"):
            h, m = map(int, hhmm.split(":"))
            db.add(OIBiasTick(index_key=index, trading_date=DAY, minute=h * 60 + m, score=value, spot=self.kite.spot))
            db.commit()

    w = World()
    monkeypatch.setattr(IX, "now_ist", lambda: w.now)
    contracts._cache.clear()
    return w


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(config, "PAPER_TRADE", False)
    monkeypatch.setattr(config, "TRADING_ENABLED", True)


# ── Auto Trade ──
def test_auto_trade_paper_day_uses_the_users_quantflux_settings(db, world):
    runner.ensure_settings(db, 1)
    world.score("10:04", 25)
    world.run(auto.ENGINE.check, "10:05")
    [pos] = db.query(OIAutoPosition).all()
    assert (pos.tradingsymbol, pos.qty, pos.mode) == ("NIFTY24800CE", 5 * 65, "paper")
    assert (pos.entry_price, pos.target_price, pos.stop_price) == (100, 220, 0.05)
    world.kite.premium = 230
    world.run(auto.ENGINE.check, "11:00")
    assert (pos.state, pos.exit_reason, pos.realised_pnl) == ("CLOSED", "TARGET", 120 * 325)
    world.score("11:04", 60)
    world.run(auto.ENGINE.check, "11:05")
    assert db.query(OIAutoPosition).count() == 1, "one call per index per day"
    assert world.kite.sent == []


def test_auto_trade_ignores_weak_and_stale_scores(db, world):
    runner.ensure_settings(db, 1)
    world.score("10:04", 19.9)
    world.run(auto.ENGINE.check, "10:05")
    world.score("10:06", 80)
    world.run(auto.ENGINE.check, "10:10")
    assert db.query(OIAutoPosition).count() == 0


def test_auto_trade_live_buys_then_rests_one_gtt(db, world, live):
    AUTO_CFG.save(db, 1, {"indices": {"NIFTY": {"mode": "live"}}})
    world.score("10:04", 40)
    world.run(auto.ENGINE.check, "10:05")
    world.run(auto.ENGINE.check, "10:06")
    world.run(auto.ENGINE.check, "10:07")
    [order] = world.kite.sent
    assert (order["order_type"], order["price"], order["tag"][:3]) == ("LIMIT", 105.0, "OIB")
    assert len(world.kite.gtts) == 1
    world.kite.get_gtts = lambda: (_ for _ in ()).throw(RuntimeError("kite down"))
    world.run(auto.ENGINE.check, "10:08")
    assert len(world.kite.gtts) == 1, "an unreadable GTT list must not cause a second GTT"


# ── Scalper ──
def test_scalper_paper_day(db, world):
    world.score("10:01", 41)
    world.score("10:02", 42)
    world.run(scalper.ENGINE.check, "10:03")
    [t] = db.query(ScalperTrade).all()
    assert (t.direction, t.state, t.option_symbol, t.option_entry_premium) == ("CE", "OPEN", "NIFTY24800CE", 100)
    world.kite.premium = 130
    world.score("10:04", 20)
    world.run(scalper.ENGINE.check, "10:05")
    assert (t.state, t.exit_reason, t.option_net_pts) == ("CLOSED", "SCORE", 29.5)
    assert world.kite.sent == []


def _scalper_live_trade(db, world):
    SCALP_CFG.save(db, 1, {"indices": {"NIFTY": {"mode": "live"}}})
    world.score("10:01", 41)
    world.score("10:02", 42)
    world.run(scalper.ENGINE.check, "10:03")
    world.score("10:04", 10)
    return db.query(ScalperTrade).one()


def test_scalper_never_sells_what_was_not_bought(db, world, live):
    world.kite.next_status = "REJECTED"
    _scalper_live_trade(db, world)
    world.kite.next_status = "COMPLETE"
    world.run(scalper.ENGINE.check, "10:05")
    assert [o["transaction_type"] for o in world.kite.sent] == ["BUY"], "a naked short would follow"


# ── ORB ──
def _orb_until_entry(db, world, mode="paper"):
    if mode == "live":
        ORB_CFG.save(db, 1, {"indices": {"NIFTY": {"mode": "live"}}})
    world.score("09:19", 12)
    world.run(orb.ENGINE.tick, "09:21")
    assert db.query(GsoTrade).count() == 0, "price is still inside the opening range"
    world.kite.spot = SPOT + 11
    world.run(orb.ENGINE.tick, "09:40")
    return db.query(GsoTrade).filter_by(index_key="NIFTY").one()


def test_orb_paper_day(db, world):
    t = _orb_until_entry(db, world)
    s = db.query(GsoSession).filter_by(index_key="NIFTY").one()
    assert (s.orh, s.orl, s.gap_regime) == (SPOT + 10, SPOT - 10, "GAP_UP")
    assert (t.direction, t.state, t.tradingsymbol) == ("CE", "OPEN", "NIFTY25000CE")
    world.kite.premium = 140
    world.run(orb.ENGINE.tick, "15:14")
    assert t.state == "OPEN"
    world.run(orb.ENGINE.tick, "15:15")
    assert (t.state, t.exit_reason, t.net_pnl_inr) == ("CLOSED", "EOD", (40 - 2) * 65)
    assert world.kite.sent == []


# ── broker ──
def test_paper_mode_blocks_every_order():
    kite = Kite()
    with pytest.raises(RuntimeError):
        Broker(kite).place_order(OrderRequest("X", Exchange.NFO, OrderSide.BUY, 65))
    assert kite.sent == []


# ── score tape ──
def test_tape_copies_each_minute_once_and_fills_gaps(db, world, monkeypatch):
    bias_tape._backfilled_at.clear()
    minute = {"now": 559}
    monkeypatch.setattr(bias_tape.api, "oi_score_latest", lambda ix: {
        "available": True, "trading_date": DAY.isoformat(), "minute": minute["now"], "score": 5.0, "expiry": "2027-01-05"})
    monkeypatch.setattr(bias_tape.api, "oi_score_day", lambda ix, day, tf: {
        "bars": [{"minute": m, "score_close": 1.0} for m in range(555, minute["now"] + 1)]})
    bias_tape.sync(db)
    bias_tape.sync(db)
    minute["now"] = 560
    bias_tape.sync(db)
    rows = db.query(OIBiasTick).filter_by(index_key="NIFTY").order_by(OIBiasTick.minute).all()
    assert [r.minute for r in rows] == list(range(555, 561))
    assert rows[4].score == 5.0


def test_yesterdays_score_is_not_copied(db, world, monkeypatch):
    monkeypatch.setattr(bias_tape.api, "oi_score_latest", lambda ix: {
        "available": True, "trading_date": "2026-12-29", "minute": 929, "score": 50.0})
    bias_tape.sync(db)
    assert db.query(OIBiasTick).count() == 0
