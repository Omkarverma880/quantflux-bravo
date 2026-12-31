# Strategy rules

Bravo runs the same three OI Lab engines as QuantFlux. The files are generated
copies, so **the trading rules live in QuantFlux's code**:

| Engine | Bravo copy | QuantFlux source |
|---|---|---|
| Auto Trade | `app/engines/oi_autotrade/` | `research/oi_autotrade/` |
| Scalper | `app/engines/scalper/` | `research/scalper/` |
| Gap + Score + ORB | `app/engines/gap_score_orb/` | `research/gap_score_orb/` |

## Changing a rule

1. Change it in QuantFlux.
2. Here, run `python scripts/sync_engines.py`, then the tests.

Never edit the copies by hand. `scripts/sync_engines.py` and `scripts/engine_fixes.py`
list every difference from QuantFlux, and `tests/test_engine_parity.py` fails when the two drift.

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

## Live-exit fixes (bravo only)

`scripts/engine_fixes.py` applies these on top of QuantFlux's code; QuantFlux still has
the original behaviour (2026-12-30). Entry rules and exit levels are unchanged.

- Scalper and ORB: a live trade closes only when Zerodha shows it sold. A refused,
  rejected, cancelled or unfilled sell is sent again for what is still held, waiting
  5, 10, 20, then 30 s between tries (`app/engines/live_exits.py`).
- Once an exit has started it is completed, even if the score or price recovers.
- Scalper: a live buy that never filled continues as a paper trade.
- Scalper: open trades are managed when scores stop, entries are paused or the index is
  disabled. Without scores only stop, target, max hold and square-off apply.
- ORB: a live position left from an earlier day is sold when the market opens.

ORB with product = future buys the future on a bearish signal. The operator trades
options only (bearish buys a put), so this is left as it is: do not use that setting.

## Premium Pulse BTST (bravo only)

Written here, in `app/engines/premium_pulse/`; it uses no QuantFlux score. All numbers below are
defaults that can be changed on the desk (`/index-strategy/premium-pulse`), for NIFTY and SENSEX.

| Step | Rule |
|---|---|
| Expiry | Nearest listed expiry on or after the next trading day, so never one that expires today |
| 09:20 | Lock one call and one put with a premium of 55 to 75, closest to 62.50. No match: that side is skipped. Zerodha connected later than 09:22: no selection that day |
| Buy | When the premium is at or above 09:20 premium x 1.5, until 15:15. One call and one put per index per day |
| Stop | 50% below the average fill, as a GTT. The percentage can change (5 to 90); the stop cannot be switched off |
| Target | Off by default. On: stop and target in one OCO GTT |
| Exit | 09:25 on the next trading day. With the target on it can instead hold until target, stop or 15:15 on expiry day |

- **No GTT possible:** five attempts over about 20 s while the engine watches the stop itself, then the position is sold.
- **Gap below the stop:** the GTT's limit order is cancelled once the premium is under its limit, the cancel is
  confirmed, and the rest is sold at 5% through the price. The loss can be far more than 50%.
- **Mode, stop, target and exit time are fixed at entry.** Changing settings never touches an open position.
- **Paper** uses live prices with slippage and estimated charges, and replays minute candles for any time the desk was offline.
- **Holidays** are in `calendar.py`, from NSE's circular. Add each new year there.
- **Tags:** `PPB` buy, `PPX` sell, `PPG` a sell sent by a GTT (label only, Zerodha gives those no tag).
- **Tables:** `premium_pulse_selection`, `_trade`, `_order`, `_gtt`, `_log`, created at startup like all others.
