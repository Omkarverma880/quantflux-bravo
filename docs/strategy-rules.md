# Strategy rules — source of truth for both accounts

The engines in this app are ports of QuantFlux equivalents. This file records
the **semantics** — what each engine does, when it enters, when it exits —
so that:

1. A ported engine here never accidentally diverges from QuantFlux's version.
2. When you tweak a rule (e.g. "entry threshold is now 40, not 35"), you
   update this file FIRST, then both repos follow it.

If a rule here contradicts the code, the code is wrong. Fix the code.

---

## Auto Trade (`app/engines/auto_trade.py`)

- **Reference:** `../quantflux/research/equity_autotrade/service.py`
  (there is no `engine.py` in that folder — `service.py` holds the logic)
- **Status:** PORTED (2026-12-30), with two documented adaptations below.

### Rules (both repos follow these)

- Entry when upstream score ≥ `entry_score` (default 35.0) during the entry
  window (09:20 — 14:45 IST).
- Exit priority on every tick:
  1. EOD square-off at `squareoff_min` (15:15), same session only
  2. Stop at `-stop_pct` off entry (default 0.5 %)
  3. Target at `+target_pct` off entry (default 1.0 %)
  4. Score exit when score drops below `exit_score` (default 12.0)
- `max_open_total` = 10, `max_open_per_symbol` = 1.
- No re-entry on the same symbol the same day (prevents churn).
- Per-symbol opt-in: both `paper_enabled` and `live_enabled` default OFF.
- Process-level rate-limit: 20 s between ticks that do work.
- Staleness: reject a snapshot older than `max_signal_age_min` (10 min) or
  flagged `is_live: false` by upstream.
- Charges per round-trip: configurable, default ₹40 (deducted from `pnl_net`).

### Bravo adaptations (forced by the architecture)

1. **Signal source.** The QuantFlux reference reads a per-symbol equity score
   from its own Postgres (`EquityScoreTick`). The public API does not expose
   that table — only the index-level OI bias score. Bravo uses one OI bias
   snapshot per tick as the market-wide direction signal, driving every
   symbol in the watchlist off the same score. The `index` config key
   (default `NIFTY`) picks which index the bias comes from.

2. **State persistence.** The reference persists positions and events in
   Postgres A (`equity_auto_position`, `equity_auto_trade_event`). Bravo has
   no positions table yet, so the engine keeps state in memory. A restart
   drops the open-positions map; broker-side orders remain in Zerodha.
   Persisting to Postgres B is the next step.

## Scalper (`app/engines/scalper.py`)

- **Reference:** `../quantflux/research/scalper/engine.py`
- **Status:** STUB
- **Rules:** TBD — port from reference.

## ORB — Opening Range Breakout (`app/engines/orb.py`)

- **Reference:** `../quantflux/research/gap_score_orb/engine.py`
- **Status:** STUB
- **Rules:** TBD — port from reference.

Known from upstream:
- Reads 09:19 bias score for direction
- Waits for 5-min OR break
- Holds to 15:15 EOD exit
- Self-rate-limited (3–10 s)

---

## Global gates (apply to every engine)

An engine may call `BROKER.place_order()` but the call becomes a paper fill
unless **all three** are true:

1. `TRADING_ENABLED=true` env var
2. `PAPER_TRADE=false` env var
3. `BROKER.is_connected()` — Account B OAuth complete, access token fresh

The engine does not need to check these — `BROKER` enforces them.

## When rules change

- Pick the new value.
- Update this file.
- Update `QUANTFLUX` equivalent in `../quantflux/research/<name>/config.py`
  (if applicable).
- Update `app/engines/<name>.py` here.
- Note the change at the top of this file with date + reason.

## Change log

- 2026-12-30 — initial document created when the two-app architecture was set up.
- 2026-12-30 — Auto Trade ported from `research/equity_autotrade/service.py`.
  Defaults unchanged; signal source swapped to index-level OI bias (no
  per-symbol equity scores on the public API); state in-memory until a
  positions table is added to Postgres B.
