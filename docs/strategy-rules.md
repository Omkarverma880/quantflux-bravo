# Strategy rules

Bravo runs the same three OI Lab engines as QuantFlux. The files are generated
copies, so **the rules live in QuantFlux's code**:

| Engine | Bravo copy | QuantFlux source |
|---|---|---|
| Auto Trade | `app/engines/oi_autotrade/` | `research/oi_autotrade/` |
| Scalper | `app/engines/scalper/` | `research/scalper/` |
| Gap + Score + ORB | `app/engines/gap_score_orb/` | `research/gap_score_orb/` |

## Changing a rule

1. Change it in QuantFlux.
2. Here, run `python scripts/sync_engines.py`, then the tests.

Never edit the copies by hand. `scripts/sync_engines.py` lists every difference
from QuantFlux, and `tests/test_engine_parity.py` fails when the two drift.

## Settings

Settings (lots, thresholds, targets, mode) are per user, in the `strategy_config`
table, and are not shared with QuantFlux. New users start with every index on paper.
Auto Trade starts from the operator's QuantFlux values of 2026-12-30
(`AUTO_TRADE_START` in `app/engines/runner.py`); Scalper and ORB start from
QuantFlux's code defaults.

## When a real order is sent

All of: `PAPER_TRADE=false`, `TRADING_ENABLED=true`, the index set to live in that
engine, and that user's Zerodha login valid today.

There is no kill switch, risk fence or daily trade cap, by the operator's choice
(2026-12-30). `app/broker.py` still refuses to sell more of an option or future than
the account holds.

## Known problems in the copied engines (live mode)

These exist in QuantFlux too. Fix them there, then sync.

- Scalper: a failed exit sell still marks the trade CLOSED, so the position stays
  open at Zerodha with nothing managing it.
- Scalper: does not confirm that the buy filled.
- Scalper: stops managing open trades, including the 15:25 square-off, if scores stop.
- ORB: after a rejected exit order, the position is not sold again.
- ORB: with product = future, a bearish signal buys the future.
