# Architecture

## Why two apps (not one with two accounts)

Zerodha pins **one static outbound IP per API key**. Running two Kite accounts
from the same process would need both keys to whitelist the same IP; that
works, but it means the whole QuantFlux codebase runs twice as often (one
score pipeline per account) for no benefit, and a single crash takes both
accounts out.

The cleaner split: QuantFlux stays the source of truth for computed scores
and runs Account A. `quantflux-bravo` is a thin consumer that runs Account B.
Each lives in its own Railway service with its own static IP. If QuantFlux
goes down, the bravo app stops acting (its score poller returns stale data
and the engines freeze on `is_live: false`) — but it doesn't lose Account A's
positions, because Account A isn't here.

## Data flow

```
┌─────────────────────────┐                     ┌────────────────────────┐
│ Zerodha Kite (Acct A)   │                     │ Zerodha Kite (Acct B)  │
└────────────▲────────────┘                     └───────────▲────────────┘
             │ orders                                        │ orders
             │                                               │
┌────────────┴────────────┐    HTTPS, X-API-Key   ┌──────────┴───────────┐
│        QuantFlux        │ ◄────────────────── │   quantflux-bravo    │
│  (Railway service A,    │ ──────────────────► │  (Railway service B, │
│   static IP A)          │   /api/public/v1/*   │   static IP B)       │
└────────────┬────────────┘                     └──────────┬───────────┘
             │                                              │
             ▼                                              ▼
       Postgres A                                      Postgres B
```

Nothing but HTTPS flows between the two boxes. No shared database. No shared
Python package. No shared ORM session.

## Request lifecycle inside quantflux-bravo

1. Background loop (`app/server.py::_engine_loop`) ticks every 1 s.
2. Each engine is called only when its `tick_interval_s` is due.
3. On its tick, an engine asks `quantflux_client.oi_score_latest()`.
4. The client sends `GET /api/public/v1/oi/score/latest` with `X-API-Key`.
5. QuantFlux reads the latest row from `OIBiasTick` (its existing table) and
   returns the score. No broker is called on the upstream side.
6. The engine decides to enter / hold / exit. If it enters, it calls
   `BROKER.place_order()`. `BROKER` honours the two global gates
   (`PAPER_TRADE`, `TRADING_ENABLED`) and falls back to a paper fill if
   live trading isn't allowed.

## Failure modes and what they mean

| upstream returns…                     | quantflux-bravo reaction             |
|---------------------------------------|--------------------------------------|
| `200 { score: 42.5, is_live: true }`  | normal operation                     |
| `200 { score: 42.5, is_live: false }` | engine should treat as stale; typically do not enter new positions |
| `200 { available: false, ... }`       | no tape yet — hold                   |
| `401`                                 | key invalid or upstream's PUBLIC_API_KEY unset — alert, stop trying |
| `429`                                 | rate-limited — back off              |
| `5xx` or connection failure           | log, retry on next tick              |
| version mismatch at boot              | **crash loud** — don't trade blind   |

## Deployment

### Railway

| setting                      | value                                            |
|------------------------------|--------------------------------------------------|
| Build                        | Dockerfile                                       |
| Start command                | `uvicorn app.server:app --host 0.0.0.0 --port $PORT` |
| Health check                 | `/api/health`                                    |
| Env vars (required)          | see `.env.example`                               |

After the first deploy, find the outbound IP in the deploy logs:

```
[LIFESPAN] ===== OUTBOUND IP: 203.0.113.42  (whitelist in Account B's Zerodha) =====
```

Whitelist that IP against Account B's Kite API key in Zerodha's developer
console. Only then will live orders go through.

### Local

```bash
pip install -r requirements.txt
cp .env.example .env
# edit .env: QUANTFLUX_API_URL, QUANTFLUX_API_KEY
uvicorn app.server:app --reload
```

## Secrets

Nothing in this repo should ever hold a real key. `.env` is gitignored.
`.env.example` has only placeholders. `config.summary()` masks secrets before
printing.

## Versioning the upstream contract

The client pins `QUANTFLUX_API_VERSION = "1.0.0"`. At boot, it calls
`/health` and asserts the server reports the same string. A mismatch is a
loud failure, not a silent downgrade, because a quietly wrong contract would
let the engines trade on a stale schema.

To bump the pinned version:
1. Change `QUANTFLUX_API_VERSION` in `app/config.py`.
2. Re-read `docs/public-api-contract.md` — if any field name or type changed,
   update the engines that read it.
3. Deploy QuantFlux with the new version first; deploy this app only after.

## What this app explicitly does NOT do

- Compute the OI bias score (it reads it)
- Write to the OI bias tape (upstream owns that)
- Run OI Lab, Kal Ka Setup, Gap+Score+ORB, or any other QuantFlux strategy
  by name — if we reuse an algorithm, we **port the semantics** into
  `app/engines/<name>.py`, we don't import the upstream module
- Talk to Account A's Zerodha API
