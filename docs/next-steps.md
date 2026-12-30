# Next steps — quantflux-bravo

> **If you are a new chat session: read this file top-to-bottom first.**
> Then read `CLAUDE.md`, `docs/architecture.md`, `docs/public-api-contract.md`,
> and `docs/strategy-rules.md`. Together they are everything you need to pick
> up this work cold.

---

## Where we are (as of 2026-12-30)

### What works
- Repo scaffolded, deployed to Railway at
  `https://quantflux-bravo-production.up.railway.app`.
- Landing page renders at `/` (WebGL hero, Flow scene only).
- Health: `/api/health` returns ok.
- **Upstream handshake works:** `/api/upstream/health` returns
  `{"status":"ok","upstream":{"version":"1.0.0",...}}` — so the public-API key,
  URL and version pin are all correct. QuantFlux's `/api/public/v1/*` is the
  only source of OI bias scores.
- **Auto Trade engine is ported** from QuantFlux's
  `../quantflux/research/equity_autotrade/service.py` into
  `app/engines/auto_trade.py`. It runs on the background loop every 30 s with
  in-memory positions. Two documented adaptations from the reference are in
  `docs/strategy-rules.md` (signal source = index OI bias; state in memory).
- **Postgres attached** on Railway and `DATABASE_URL` referenced in the
  bravo service.
- **Phase C.1 (DB + models) done.** `app/db/{base,session,models}.py`;
  five tables (`users`, `zerodha_session`, `watchlist_symbol`,
  `auto_trade_position`, `auto_trade_event`); created at lifespan.
- **Phase C.2 (Zerodha login for Account B) done** at the code level:
  `app/auth.py`, `app/zerodha_auth.py`, `app/routes/auth_routes.py`,
  SessionMiddleware in `app/server.py`, broker auto-connects from the
  stored token on startup, landing page has a fade-in sign-in modal
  that posts to `/api/auth/login`. `/api/engines/status` now also
  reports `broker_connected`.

- **React frontend** (`frontend/`, copied from QuantFlux): Dashboard, OI Lab
  (Score Bias), Trade History, Settings, all themes.
- **Account data** (`app/account.py`, read-only): funds, positions, day P&L.
  Orders are archived to `order_history` every 10 min while a user has a
  Zerodha session, because Kite only returns the current day.

### What does NOT work yet
- **Kill switch, P&L fence, day-loss control, auto-squareoff** are not ported.
  They send orders: port QuantFlux's MARKET-to-protected-LIMIT conversion
  (`core/broker.py::_live_order`) and test it first.
- **OI Lab Auto Trade / Scalper / ORB** are not ported. The Auto Trade tab in
  QuantFlux's OI Lab is `research/oi_autotrade` (index options, call/put), NOT
  `research/equity_autotrade` which `app/engines/auto_trade.py` was ported from.
- **`app/engines/auto_trade.py` keeps positions in memory** (Phase C.3).
- **`BROKER` is one shared object**: the last user to connect Zerodha owns it.
  Must become per-user before any engine trades live.

---

## Target end-state (what "done" looks like)

A production app on Account B that:

1. Lets the user sign in with **Account B's** Zerodha credentials from a Sign
   in button on the landing page, using the same OAuth dance QuantFlux uses.
2. Persists Zerodha access tokens to Postgres B so engines keep working after
   a restart.
3. Reads the OI bias score from QuantFlux's public API once a tick and runs
   Auto Trade / Scalper / ORB against Account B's broker.
4. Shows a minimal dashboard: engine status chips, open positions, today's
   trades, P&L, toggle paper/live per symbol, list of recent scores.
5. Stays stable while QuantFlux is up, and degrades gracefully (holds
   positions, stops opening new ones) when QuantFlux is down.

---

## Architecture mirror — login + DB

The user wants the **same shape** QuantFlux has. Port the patterns, not the
code — the second app is a separate repo with no shared package.

### Reference files in QuantFlux to study (read-only)

| what | QuantFlux path |
|------|---------------|
| Zerodha OAuth login route | `../quantflux/app/routes/auth_routes.py` |
| Access-token storage | `../quantflux/core/auth.py` (UserZerodhaAuth), `../quantflux/core/models.py` (ZerodhaSession) |
| Broker wrapper around KiteConnect | `../quantflux/core/broker.py` |
| DB engine, Base, get_db | `../quantflux/core/database.py` |
| SQLAlchemy model pattern | `../quantflux/core/models.py` |
| Settings page (re-login, status) | `../quantflux/frontend/src/components/Layout.jsx` (Zerodha dock) |

Do NOT import any of these — read them as reference and create the bravo
equivalents in this repo. The two apps share zero Python code.

### What this app's DB needs (Phase C.1)

Minimum tables for a working Account B app:

| table | purpose |
|-------|---------|
| `users` | one row per human; maps a session cookie to a user_id (likely always 1 for now — single-operator app) |
| `zerodha_session` | access token + request token + login timestamp per user, mirrors QuantFlux's model |
| `auto_trade_position` | one row per Auto Trade position so restarts don't lose state (ports fields from `../quantflux/research/equity_autotrade/models.py`) |
| `auto_trade_event` | append-only log of every signal / entry / exit (also from the reference) |
| `watchlist_symbol` | which symbols are eligible, with paper_enabled / live_enabled flags |

Later phases add `scalper_*` and `orb_*` tables when those engines land.

Use SQLAlchemy 2.0 + `Base.metadata.create_all(bind=engine)` at startup, same
pattern as QuantFlux. No Alembic for v1 — keep it simple; add migrations when
schema changes become frequent.

---

## Phases (do them in order — each has a clear "done" test)

### Phase C.1 — Database + models

**Goal:** Postgres on Railway, SQLAlchemy models, `get_db` dep, tables
auto-created at startup. No functional change to engines yet.

**Files to create**
- `app/db/__init__.py`
- `app/db/base.py` — `Base = declarative_base()`
- `app/db/session.py` — engine + `SessionLocal` + `get_db` (FastAPI dep)
- `app/db/models.py` — the five tables above
- Wire `Base.metadata.create_all(bind=engine)` into the lifespan hook in
  `app/server.py`
- Add Postgres to Railway (New → Database → PostgreSQL), link to the
  bravo service — Railway will inject `DATABASE_URL` automatically

**Done when**
- The lifespan log reads `[LIFESPAN] Database tables verified / created.`
- `psql $DATABASE_URL -c '\dt'` shows all five tables.
- `/api/health` still returns ok.

### Phase C.2 — Zerodha login for Account B

**Goal:** a working Sign in button on the landing page that walks the user
through Account B's Zerodha OAuth and persists the access token.

**Files to create**
- `app/auth.py` — session cookie helpers (login_required FastAPI dep)
- `app/zerodha_auth.py` — port of `UserZerodhaAuth` from the reference
- `app/routes/auth_routes.py` — `/api/auth/login`, `/api/auth/callback`,
  `/api/auth/logout`, `/api/auth/status`
- `app/server.py` — mount the new router

**Edit**
- `app/static/index.html` — the Sign in button currently links to
  `https://www.quantflux.in`. Change the `<a class="sign" href="…">` to
  `href="/api/auth/login"` and make it an `<a>` not a form.
- `app/broker.py` — on startup, if there's a valid stored access token for
  user_id 1, call `BROKER.connect(access_token)` so engines can trade live.

**Env vars to add on Railway**
- `KITE_API_KEY=<Account B's API key>`
- `KITE_API_SECRET=<Account B's API secret>`
- `KITE_REDIRECT_URL=https://quantflux-bravo-production.up.railway.app/api/auth/callback`
  — register this exact URL in Account B's Zerodha developer console

**Done when**
- Click Sign in → Zerodha login page → enter creds → Zerodha redirects to
  `/api/auth/callback?request_token=…` → bravo exchanges it for an access
  token, stores in `zerodha_session`, sets a session cookie, redirects to `/`.
- `/api/auth/status` returns `{"connected": true, "user_id": "...", ...}`.
- `/api/engines/status` now shows `broker_connected: true` in its summary
  (add this field while you're there).

### Phase C.3 — Persist Auto Trade positions

**Goal:** Auto Trade's open positions and events survive a restart.

**Edit**
- `app/engines/auto_trade.py` — replace `self.positions: list[Position]`
  with DB-backed load/save via the new `AutoTradePosition` model.
- Add `load_open_on_boot()` called by the engine's first tick so open
  positions resume monitoring after a deploy.

**Done when**
- Open a paper position → restart the container → the position still shows
  under `/api/engines/auto_trade/status`.
- Exit events are appended to `auto_trade_event` and visible.

### Phase C.3b — Dashboard analytics parity with QuantFlux

Add the QuantFlux-style Dashboard tiles that bravo currently lacks because
they require broker data: Margin, Day P&L, Strategy P&L (from
``auto_trade_position``), Positions (from broker), Kill Switch (cancel
all + squareoff), Auto-Squareoff Fence, Advanced P&L Fence, Day-Loss
Control, lifetime Analytics strip (Net P&L / Win Rate / Fills / Traded /
Best Day / Worst Day / Avg Win / Avg Loss / Expectancy / Profit Factor
/ Streak). Depends on extending ``app/broker.py`` with ``margin()``,
``positions()``, ``orders()`` wrappers around KiteConnect, and surfacing
them through a new ``app/routes/broker_routes.py``. Scalper + ORB engines
should be ported before this phase lands.

### Phase C.4 — Port Scalper

**Reference:** `../quantflux/research/scalper/engine.py`
**Target:** `app/engines/scalper.py`
**Signal:** same OI bias score from upstream; keep rules identical to the
reference (document any forced adaptation in `docs/strategy-rules.md`).
**Persist:** `scalper_trade` table (same pattern as Auto Trade).

### Phase C.5 — Port ORB

**Reference:** `../quantflux/research/gap_score_orb/engine.py`
**Target:** `app/engines/orb.py`
**Signal flow:** uses the 09:19 bias score for direction, then OR break on
Account B's spot/futures. Document any forced adaptation.

### Phase C.6 — Minimal dashboard UI

**Goal:** a single page served under `/dashboard` (behind `login_required`)
that shows what the user actually needs to run the app day-to-day. Don't
build a full SPA — keep it to one HTML page with vanilla JS or HTMX fetching
JSON from the existing API.

**Panels**
- Zerodha dock: connected name + user_id, expiry countdown, Sign out /
  Re-login buttons (same pattern as QuantFlux's Layout).
- Engine strip: status chip per engine (active / idle / error), last tick time.
- Watchlist table: add/remove symbols, flip paper/live toggles.
- Today's positions table: symbol, entry, SL, target, LTP, P&L, exit button.
- Latest score card: refreshes every 30 s from `/api/score/latest`.

---

## Hard boundaries (DO NOT cross — these are standing rules)

| rule | why |
|------|-----|
| Never import `research.*` from QuantFlux. | The repos share no Python code — only the HTTP contract. If you need upstream data, add an endpoint in QuantFlux, update `docs/public-api-contract.md`, then read it here. |
| Never recompute the OI bias score here. | Two implementations drift silently. QuantFlux is the single source of truth. |
| Never touch the QuantFlux repo from a chat opened in bravo's folder. | Different session, different context. If upstream needs a change, open a new chat in `../quantflux/` for it. |
| Never commit without being asked. | The user commits manually. |
| Default `PAPER_TRADE=true`, `TRADING_ENABLED=false`. Live needs both env flags AND the per-symbol live toggle. | Three independent gates so no single config mistake flips the whole app to live. |
| Any rule in `docs/strategy-rules.md` is the authoritative spec. Code that disagrees is the bug. | One place to settle "what does this engine actually do." |

---

## Session-start ritual (first message to paste into any new chat)

Copy-paste this exactly into a fresh chat opened in
`D:\Market\2026\Quantflux\quantflux-bravo\`:

```
Read these files in order before anything else:
1. CLAUDE.md
2. docs/architecture.md
3. docs/public-api-contract.md
4. docs/strategy-rules.md
5. docs/next-steps.md  ← this file; tells you current state and phase order

Then start Phase C.1 (Database + models). Don't jump ahead — each phase has
a clear "done" test and the later ones depend on the earlier ones. Follow
the hard boundaries in docs/next-steps.md — especially: do not import
anything from ../quantflux/, do not recompute scores here, do not commit.
```

---

## Troubleshooting notes (things that have already been debugged — don't re-debug)

- **PowerShell's `curl` is not real curl.** Use `curl.exe` on Windows to
  test the APIs. `curl -H "X-API-Key: …"` fails with a PowerShell binding
  error because `curl` is aliased to `Invoke-WebRequest`.
- **The sign-in button on the landing page links to `https://www.quantflux.in`**
  because that's what the hero HTML shipped with. This is NOT a bug in
  the auth flow — the flow isn't built yet. Fixing the link is part of
  Phase C.2.
- **The Auto Trade engine is already ticking every 30 s** but every tick
  short-circuits on `broker_connected == false` until Phase C.2 is done.
- **The outbound static IP for this Railway service** is in the deploy
  logs — search for `OUTBOUND IP:`. Whitelist that IP against Account B's
  Zerodha API key BEFORE trying to go live with real orders.

---

## Open questions the user needs to answer at some point

- Should there be user-level auth at all, or is this a single-operator app
  where a session cookie is enough? (Assume single-operator unless told
  otherwise — one row in `users`, no signup flow.)
- Account B's capital allocation per trade — same `20,000` default as the
  QuantFlux reference, or different? (Default to same; make configurable.)
- Which indices does Scalper need (NIFTY only, or SENSEX / BANKNIFTY too)?
- Dashboard: build a one-page vanilla HTML UI, or a tiny React/Vite app
  consistent with QuantFlux's stack? (Recommend vanilla HTML for v1 — keeps
  the dependency surface tiny and avoids a build step.)

If a user message doesn't answer one of these and you're about to make the
decision for them, pick the default above and keep going — but note the
assumption in your reply so they can redirect.
