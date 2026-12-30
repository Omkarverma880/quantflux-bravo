"""
Live-trading fixes bravo applies on top of QuantFlux's engines (used by sync_engines.py).

Each entry is (QuantFlux's text, bravo's text). Entry rules and exit levels are untouched:
the fixes only make sure a live position is really sold, and that open trades are managed
even when scores stop or entries are paused. Drop an entry once QuantFlux has the same fix;
the sync stops with an error if the original text is no longer there.
"""

CUT = object()      # (start, CUT, end): remove from start up to, not including, end

SCALPER = [
    ("from app.engines import indices as IX\n",
     "from app.engines import indices as IX\nfrom app.engines import live_exits as LIVE\n"),
    # Sell first; the trade stays OPEN until Zerodha confirms the sale.
    ('''    exit_spot = exit_bar.get("spot")
    if exit_spot is None:
''', '''    sold = LIVE.close_scalper(t, broker, reason)
    if sold is None:
        db.commit()
        return
    reason = (t.config_snapshot or {}).get("exit_pending") or reason
    exit_spot = exit_bar.get("spot")
    if exit_spot is None:
'''),
    ("    # Live sell: only if this trade was opened as live", CUT, "    t.events = events\n    db.commit()\n\n\ndef _live_allowed"),
    ('''    t.events = events
    db.commit()


def _live_allowed''', '''    if sold.price is not None and t.option_entry_premium is not None:
        t.option_exit_premium = sold.price
        pnl = _option_pnl(float(t.option_entry_premium), sold.price, int(t.option_qty or 0),
                          float(icfg.get("slippage_points") or 0.0))
        t.option_gross_pts, t.option_cost_pts = pnl["gross"], pnl["cost"]
        t.option_net_pts, t.option_pnl_inr = pnl["net"], pnl["inr"]
        t.result = SIG.classify(float(t.option_net_pts))
        events.append({"at": datetime.utcnow().isoformat(), "what": "live_sold",
                       "order_id": sold.order_id, "exit_premium": sold.price})
        logger.info("scalper live sold: #%s %s at %s reason=%s", t.id, t.option_symbol, sold.price, reason)
    t.events = events
    db.commit()


def _live_allowed'''),
    ("def _place_live_sell(", CUT, "def _try_open("),
    # Open trades are managed even when new entries are off.
    ("                   broker=None) -> dict:\n    \"\"\"Run one minute's logic",
     "                   broker=None, entries: bool = True) -> dict:\n    \"\"\"Run one minute's logic"),
    ('''    if not icfg.get("enabled"):
        return {"index": index, "action": "disabled"}
''', '''    entries = entries and bool(icfg.get("enabled"))
'''),
    ('''        if cur["minute"] >= int(snap.get("squareoff") or icfg["squareoff"]):''',
     '''        clock = now_dt.hour * 60 + now_dt.minute - 1 if source == "paper" else 0
        if max(cur["minute"], clock) >= int(snap.get("squareoff") or icfg["squareoff"]):'''),
    ('''        if SIG.should_exit_on_score(t.direction, float(cur["score_close"]), icfg):
            _close''', '''        if cur["score_close"] is not None and SIG.should_exit_on_score(
                t.direction, float(cur["score_close"]), icfg):
            _close'''),
    ('''    # Count limits off fresh signals (not counting earlier closes)
''', '''    if not entries:
        return {"index": index, "action": "exits_only", "closed": [t.id for t in closed_now]}
    # Count limits off fresh signals (not counting earlier closes)
'''),
    ('''def check(db, user_id: int, broker=None) -> dict:
''', '''def _clock_bar(broker, index: str, bars: list[dict], minute: int) -> dict:
    """The last closed minute without a score: price straight from Zerodha."""
    spot = PX.live_quote(broker, *reversed(IX.get(index)["spot"].split(":")))
    if spot is None:
        spot = next((b["spot"] for b in reversed(bars) if b["spot"] is not None), None)
    return {"minute": minute, "spot": spot, "score_close": None}


def _finish_live(db, user_id: int, broker) -> None:
    """Confirm live buys and keep working on live exits that are not sold yet."""
    now = _ist_now()
    for t in _open_trades(db, user_id):
        if not LIVE.is_live(t):
            continue
        LIVE.bought(t, broker)
        pending = (t.config_snapshot or {}).get("exit_pending")
        if pending:
            bars = _load_bars(db, t.index_key, now.date())
            bar = _clock_bar(broker, t.index_key, bars, now.hour * 60 + now.minute - 1)
            _close_trade(db, t, bar, pending, CFG.index_cfg(CFG.load(db, user_id), t.index_key),
                         [b for b in bars if b["minute"] > (t.entry_minute or 0)], broker=broker)
        db.commit()


def check(db, user_id: int, broker=None) -> dict:
'''),
    ('''    now_s = _time.time()
    last = _user_last_check''', '''    now_s = _time.time()
    if now_s - _live_last_check.get(user_id, 0.0) >= 5:
        _live_last_check[user_id] = now_s
        _finish_live(db, user_id, broker)
    last = _user_last_check'''),
    ("_user_last_check: dict[int, float] = {}\n",
     "_user_last_check: dict[int, float] = {}\n_live_last_check: dict[int, float] = {}\n"),
    ('''    if not cfg.get("running"):
        return {"ok": True, "paused": True}
    now = _ist_now()''', '''    running = bool(cfg.get("running"))      # "Pause entries" pauses entries, not exits
    now = _ist_now()'''),
    ('''        if not icfg.get("enabled"):
            continue
        # one run per''', '''        # one run per'''),
    ('''        if not bars:
            results.append({"index": idx, "action": "no_tape"})
            continue
        # latest CLOSED minute = max minute < minute_now
        closed = [b for b in bars if b["minute"] < minute_now]
        if not closed:
            results.append({"index": idx, "action": "forming"})
            continue
        last = closed[-1]
        if minute_now - last["minute"] > max_age:
''', '''        # latest CLOSED minute = max minute < minute_now
        closed = [b for b in bars if b["minute"] < minute_now]
        last = closed[-1] if closed else None
        if last is None or minute_now - last["minute"] > max_age:
            # No usable score: keep managing open trades on Zerodha's own prices.
            if _open_trades(db, user_id, "paper", idx):
                bar = _clock_bar(broker, idx, closed, minute_now - 1)
                process_minute(db, user_id, "paper", idx, closed + [bar], bar["minute"], now, cfg,
                               broker=broker, entries=False)
            if last is None:
                results.append({"index": idx, "action": "forming" if bars else "no_tape"})
                continue
'''),
    ('''last["minute"], now, cfg, broker=broker))
    return {"ok": True, "paused": False,''', '''last["minute"], now, cfg, broker=broker, entries=running))
    return {"ok": True, "paused": not running,'''),
    ('''                      f"at {o.entry_spot:g}")
''', '''                      f"at {o.entry_spot:g}")
            if (o.config_snapshot or {}).get("exit_pending"):
                state = "EXIT PENDING"
                detail = f"#{o.id} not sold yet: {LIVE.problems.get(f'scalper {o.id}', 'selling')}"
'''),
]

ORB = [
    ("from app.engines import indices as IX\n",
     "from app.engines import indices as IX\nfrom app.engines import live_exits as LIVE\n"),
    # SQUARE_OFF_PENDING: a rejected, cancelled or unfilled sell is sent again.
    ("            if trade.mode == \"paper\":\n                # paper already settled in _fire_squareoff", CUT,
     "    def _check_exit_conditions("),
    ("    def _check_exit_conditions(", '''            if trade.mode == "live":
                self._live_exit(db, broker, trade, now, reason="EOD")

    def _live_exit(self, db, broker, trade, now, reason: str) -> None:
        """Take the next step in selling a live trade. It closes only once it is sold."""
        from app.engines.gap_score_orb.models import GsoSession
        session = db.query(GsoSession).filter(GsoSession.id == trade.session_id).first()
        if trade.state != "SQUARE_OFF_PENDING":
            trade.state = session.state = "SQUARE_OFF_PENDING"
            trade.exit_reason = reason
            _ev(trade, "EXIT_STARTED", reason=reason)
        position = f"orb {trade.id}"
        sold = LIVE.sell(broker, position, trade.tradingsymbol, trade.exchange, int(trade.qty), f"GSX-{trade.id}-")
        if sold is None:
            why = LIVE.problems.get(position)
            if why and why != session.note:
                session.note = why
                _ev(trade, "NOT_SOLD_YET", why=why)
            return
        trade.exit_order_id = sold.order_id
        trade.exit_fill_price = sold.price or trade.exit_fill_price or trade.entry_fill_price
        trade.exit_spot = _spot_now(broker, trade.index_key) or trade.entry_spot
        trade.exit_at = now
        trade.exit_status = "COMPLETE" if sold.price else "NO_HOLD"
        self._finalize_pnl(trade)
        trade.state = session.state = "CLOSED"
        session.outcome, session.note = "TRADED_CLOSED", None
        _ev(trade, "CLOSED", pnl=trade.net_pnl_inr)
        _ev(session, "CLOSED")

    def _check_exit_conditions('''),
    # The original live branches below this line are no longer reached.
    ('''        """Fire the SELL for the full remaining qty. Hold-gated for live."""
''', '''        """Settle a paper trade; a live one goes to _live_exit."""
        if trade.mode == "live":
            return self._live_exit(db, broker, trade, now, reason)
'''),
    # Manual square-off used to mark a trade closed when holdings could not be read.
    ('''            if trade.mode == "live" and broker is not None:
                held = _held_qty(broker, trade.tradingsymbol)
                if held is not None and held > 0:
                    # Still held — the first sell truly didn't land. Try once more.
                    self._fire_squareoff(db, broker, trade, now, reason="MANUAL_RETRY")
                    db.commit()
                    return {"ok": True, "state": trade.state,
                            "message": "retry sell placed"}
''', '''            if trade.mode == "live":
                self._live_exit(db, broker, trade, now, reason="MANUAL")
                db.commit()
                return {"ok": True, "state": trade.state,
                        "message": "sold" if trade.state == "CLOSED" else "still selling"}
'''),
    ('''        self._fire_squareoff(db, broker, trade, now, reason="MANUAL")
''', '''        if trade.mode == "live" and trade.state == "PENDING_ENTRY":
            return {"ok": False, "why": "the buy has not filled yet"}
        self._fire_squareoff(db, broker, trade, now, reason="MANUAL")
'''),
    # A live position left from an earlier day is sold, not just marked closed.
    ('''                self._force_close(db, broker, t, now, reason="STALE_EOD")
''', '''                if t.mode == "live":
                    self._live_exit(db, broker, t, now, reason="STALE_EOD")
                    db.commit()
                    continue
                self._force_close(db, broker, t, now, reason="STALE_EOD")
'''),
]
