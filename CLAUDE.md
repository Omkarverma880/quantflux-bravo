# CLAUDE.md — quantflux-bravo

> Read this file first, every new chat session. It is the project's working
> memory — it exists because chat context doesn't survive between sessions,
> and this file is how a fresh model instance catches up in one minute instead
> of re-deriving the architecture from scratch.

---

## What this app is

A **second trading app** that runs the same automated engines as QuantFlux, but
on a **second Zerodha account** (Account B).

## Why it exists (don't skip — this shapes every decision)

- Zerodha's API pins **one static outbound IP per API key**. The user has two
  Zerodha accounts — Account A (existing) and Account B (new). They cannot
  share an API key, and whichever IP the second key whitelists must be
  reachable from where that account's orders originate.
- QuantFlux is already deployed to a Railway service with its own static IP,
  whitelisted against Account A's Kite API key.
- Cloning QuantFlux to a second Railway service "just to get a second static
  IP" wastes build time and splits the source of truth for computed scores.
  Two codebases drifting apart silently is the worst possible outcome.
- **The chosen architecture:** QuantFlux exposes its score data via a frozen,
  read-only public API. This app consumes that API, runs its own engines
  (Auto Trade / Scalper / ORB), and places orders against Account B.
  QuantFlux never knows this app exists.

## Hard boundaries

| this app                                             | QuantFlux                                   |
|------------------------------------------------------|---------------------------------------------|
| reads scores via `GET /api/public/v1/*`              | computes and stores the scores              |
| broker = Account B's Kite API                        | broker = Account A's Kite API               |
| runs Auto Trade / Scalper / ORB                      | runs OI Lab + 20+ other strategies          |
| writes to **its own** Postgres                       | writes to **its own** Postgres              |
| mirrors the score tape, never computes it            | owns OI Lab + bias-tape writer              |
| talks to QuantFlux only over HTTPS                   | does not know this app exists               |

**Never port the score-computing code into this app.** If you think you need to,
you're almost certainly wrong — if the score is broken or missing, fix it in
QuantFlux. Two implementations of the same score will drift and you will chase
ghost bugs forever.

## Data flow

```
Zerodha (Account A)                Zerodha (Account B)
       ▲                                  ▲
       │ orders                           │ orders
       │                                  │
┌──────┴──────┐  HTTPS, X-API-Key  ┌──────┴──────────┐
│  QuantFlux  │  ◄──  score/latest ◄│ quantflux-bravo │
│  (Account A) │  ──►  rows/bars   ►│  (Account B)    │
└──────┬──────┘                     └──────┬──────────┘
       │                                   │
       ▼                                   ▼
   Postgres A                           Postgres B
```

- QuantFlux computes the OI bias score once a minute (its existing background
  loop). Score lands in Postgres A.
- This app polls `/api/public/v1/oi/score/latest` every 20–60 s, reads the
  current bias, decides whether to enter a trade.
- This app's orders never go through QuantFlux — they go straight to Zerodha
  via `kiteconnect` using **Account B's** keys.

## Standing constraints (from the user, carry across sessions)

- **Never touch the QuantFlux repo from this app's chat sessions.** If you
  need to adjust the public API, start a new chat in the QuantFlux repo. The
  contract between the two apps (`docs/public-api-contract.md`) is frozen —
  if you need to extend it, add a new endpoint; never change the shape of an
  existing one.
- **This is a production trading system.** The user manages real money across
  two Zerodha accounts. Zero tolerance for silent breakage.
  - Default `PAPER_TRADE=true`, `TRADING_ENABLED=false`. Live trading requires
    BOTH env flags on the server AND an explicit per-stock live toggle.
  - Paper mode never calls the broker's order endpoints — not even for
    "pre-flight" checks.
- **Take nothing from QuantFlux unless the user specifically says so** (2026-12-31): no
  `sync_engines.py` run, no copying. Until then `test_engine_parity.py` fails, as QuantFlux has moved on.
- **Never commit without being asked.** The user runs `git commit` themselves.
- **Don't invent features.** The engines ported here must match QuantFlux's
  equivalent engines in semantics — the reference files live at
  `../quantflux/research/<engine_name>/` on the user's disk.
- **Keep the chat lean.** Terse responses. Don't narrate internal thinking.

## File map

```
app/
├── __init__.py
├── server.py              FastAPI app, lifespan, router mounts, landing
├── config.py              env loader — single source of truth for settings
├── quantflux_client.py    HTTP client for /api/public/v1/* (httpx, retries,
│                          pins API_VERSION, 10 s timeout, bearer auth)
├── broker.py              order gateway used by the engines
├── access.py              who may see what: approval, SECTIONS, admin = ADMIN_USERNAME
├── account.py             read-only funds / positions / P&L + order-history archive
├── zerodha_auth.py        per-user Kite credentials, tokens, OAuth
├── routes/
│   ├── health_routes.py   GET /api/health, /api/outbound-ip (IP to whitelist, no login)
│   ├── score_routes.py    GET /api/score/latest → proxies to QuantFlux
│   ├── engines_routes.py  GET /api/engines/status
│   ├── users_routes.py    /api/admin/users: approve, block, choose sections (admin only)
│   └── {oi_autotrade,scalper,gap_score_orb}_routes.py   GENERATED copies
├── engines/
│   ├── oi_autotrade/ scalper/ gap_score_orb/ indices.py  GENERATED copies, never hand-edit
│   ├── premium_pulse/     bravo's OWN strategy (BTST on premium, no score); not in QuantFlux's sync
│   ├── runner.py          schedules the engines and the tape, 09:15-15:30
│   ├── bias_tape.py       copies QuantFlux's minute scores into Postgres B
│   ├── live_exits.py      sells a live position and confirms it
│   └── host.py market_store.py   what the copies expect from QuantFlux's core
└── static/
    └── index.html         public landing + sign-in (WebGL hero)

frontend/                  React app for every signed-in page. Components, themes and
                           analytics are COPIED from ../quantflux/frontend (user approved).
                           Build: cd frontend && npm ci && npm run build (Docker does this)

scripts/sync_engines.py       regenerates the engine copies from ../quantflux (reads only)
scripts/engine_fixes.py       bravo's live-exit fixes, applied by the sync

docs/
├── architecture.md              why two apps, data flow, deployment
├── public-api-contract.md       frozen copy of QuantFlux's docs/public-api.md
└── strategy-rules.md            engine semantics; both apps follow these

tests/
└── test_quantflux_client.py
```

## Session-start ritual

When a new chat opens in this repo, the first user message is typically:

> "Read CLAUDE.md, docs/architecture.md, and docs/public-api-contract.md
> before anything else. Then <task>."

Do exactly that. Then confirm you understand the hard boundaries above before
suggesting any code change.

## Common tasks and where they belong

| Task                                                 | Where it lives                                 |
|------------------------------------------------------|------------------------------------------------|
| Change an engine rule                                | **QuantFlux repo**, then `scripts/sync_engines.py` |
| Change how we fetch the score                        | `app/quantflux_client.py`                      |
| Add a new endpoint to the public API                 | **QuantFlux repo**, then update the contract   |
| Change Account B broker behaviour                    | `app/broker.py`                                |
| Change what the landing shows                        | `app/static/index.html`                        |
| Change any signed-in page                            | `frontend/src/`                                |
| Add a page, or change who can see it                 | `app/access.py`, `app/server.py`, `frontend/src/pages.jsx` |
| Change engine scheduling                             | `app/engines/runner.py`                        |

## What NOT to do

- Do not create a `research/` folder here that mirrors QuantFlux's — engines
  live in `app/engines/`. QuantFlux's `research/` is reserved for the
  score-computing code; this app has none of that.
- Do not add a router without `Depends(auth.needs(...))` in `server.py`: people who register see nothing until
  the admin approves them. `tests/test_access.py` checks every API route.
- Do not compute scores for the tape. `bias_tape.py` only copies QuantFlux's published minutes.
- Do not import any QuantFlux module at runtime. Engine code is copied by
  `scripts/sync_engines.py`; live data comes only through the HTTP contract.
- Do not add a kill switch, risk fence or daily trade cap (user's decision, 2026-12-30).
  Exception: Premium Pulse has its own "Stop new entries" switch, which the user asked for (2026-12-31).
- Premium Pulse is written and changed here. Every live exit must go through `_work_exit` in its engine.
- ~~Do not add any dashboard that duplicates QuantFlux's Dashboard~~ —
  superseded 2026-12-30: the operator asked for a QuantFlux-shaped dashboard
  in bravo, served at `/dashboard`. It shows Zerodha session, engine chips,
  OI bias score (fetched via the public API, NOT recomputed) and placeholder
  slots for positions/trades. Score-computing code still never ships here.

## Related

- Upstream: QuantFlux at `../quantflux/` on this disk (and on GitHub)
- Upstream public-API source: `../quantflux/docs/public-api.md`
- Upstream reference engines (for porting):
  - Auto Trade → `../quantflux/research/oi_autotrade/`
  - Scalper   → `../quantflux/research/scalper/`
  - ORB       → `../quantflux/research/gap_score_orb/`
