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

- **Reference:** `../quantflux/research/equity_autotrade/engine.py`
- **Status:** STUB
- **Rules:** TBD — port from reference.

Standing config to confirm during port:
- entry threshold (OI bias score magnitude)
- max concurrent positions
- per-stock live toggle (should default OFF)
- rate limit (QuantFlux default: 20 s between ticks per user)
- max signal age (QuantFlux default after Dec 2026: 10 min)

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
