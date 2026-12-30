# QuantFlux Public API — v1

Read-only API that sibling applications (e.g. `quantflux-bravo`) consume so a
second Zerodha account can run its own engines against its own static IP
without duplicating QuantFlux's score-computing code.

**Status:** frozen contract. Breaking changes bump the URL prefix (`/v1/` → `/v2/`).

---

## Base URL

Production: `https://<your-quantflux-domain>/api/public/v1`
Local dev:  `http://localhost:8000/api/public/v1`

## Enabling

Set the `PUBLIC_API_KEY` env var on the QuantFlux Railway service, then redeploy.

```
PUBLIC_API_KEY=<long-random-string>
```

Multiple keys separated by commas are accepted so you can rotate without
downtime:

```
PUBLIC_API_KEY=old-key-being-rotated,new-key-primary
```

When `PUBLIC_API_KEY` is unset or empty, **every request to `/api/public/v1/*`
returns `401 public api not enabled`**. That is the default.

## Authentication

Send the key on every request via one of:

```http
X-API-Key: <your key>
```

```http
Authorization: Bearer <your key>
```

Keys are compared in constant time.

## Rate limit

120 requests per 60 seconds per key, enforced in-memory on the server. A
once-a-minute score consumer uses ~1% of this budget. Exceeding it returns
`429 rate limit exceeded`.

---

## Endpoints

### GET `/health`
Verify the key works and read the API version.

**Response**
```json
{
  "status": "ok",
  "version": "1.0.0",
  "server_time": 1735561023.1
}
```

### GET `/meta`
Static listing of what this API exposes, timeframes it supports, and rate limits.

### GET `/oi/sessions`
Trading dates for which the OI bias tape has recordings for an index.

**Query params**
| name  | type | default | notes |
|-------|------|---------|-------|
| index | str  | NIFTY   | one of NIFTY, SENSEX, BANKNIFTY |
| limit | int  | 60      | max 400 |

**Response**
```json
{
  "status": "ok",
  "available": true,
  "index": "NIFTY",
  "count": 23,
  "sessions": [
    { "trading_date": "2026-12-29", "minutes": 376, "from": "09:15", "to": "15:30" },
    ...
  ]
}
```

### GET `/oi/score/latest`
Most recent OI bias score for an index.

If the tape has nothing for today (market closed, Zerodha disconnected), the
response falls back to the last available minute of the most recent recorded
session and sets `is_live: false`.

**Query params**
| name  | type | default | notes |
|-------|------|---------|-------|
| index | str  | NIFTY   | one of NIFTY, SENSEX, BANKNIFTY |

**Response**
```json
{
  "status": "ok",
  "available": true,
  "index": "NIFTY",
  "is_live": true,
  "trading_date": "2026-12-30",
  "minute": 683,
  "time": "11:23",
  "score": 42.5,
  "label": "Bullish",
  "spot": 25307.45,
  "spot_change_pct": 0.24,
  "pcr_oi": 1.08,
  "max_pain": 25300.0,
  "straddle": 128.7,
  "atm_iv": 11.4,
  "expiry": "2027-01-01",
  "dte": 2,
  "captured_at": "2026-12-30T05:53:12.014000"
}
```

### GET `/oi/score/day`
Full OI bias tape for one session, bucketed to a timeframe.

**Query params**
| name      | type | default | notes |
|-----------|------|---------|-------|
| index     | str  | NIFTY   | one of NIFTY, SENSEX, BANKNIFTY |
| day       | str  | *latest*| ISO date `YYYY-MM-DD`. If omitted, the newest recorded session is returned. |
| timeframe | int  | 1       | one of 1, 5, 15, 30, 60 |

**Response**
```json
{
  "status": "ok",
  "available": true,
  "index": "NIFTY",
  "timeframe": 1,
  "trading_date": "2026-12-30",
  "bars": [
    {
      "minute": 555,
      "time": "09:15",
      "ticks": 1,
      "score_open": 12.0,
      "score_close": 12.0,
      "score_high": 12.0,
      "score_low": 12.0,
      "score_avg": 12.0,
      "label": "Neutral",
      "spot": 25200.5,
      "spot_change_pct": 0.0,
      "pcr_oi": 1.02,
      "max_pain": 25200.0,
      "straddle": 130.1,
      "atm_iv": 11.2,
      "dte": 2
    },
    ...
  ]
}
```

---

## Error shape

Non-HTTP-error failures (bad params, DB hiccups) are returned as:

```json
{ "status": "error", "message": "<short reason>" }
```

HTTP errors use the standard FastAPI envelope:

```json
{ "detail": "invalid api key" }
```

Common statuses:

| code | reason |
|------|--------|
| 401  | missing key, invalid key, or `PUBLIC_API_KEY` unset on server |
| 429  | rate limit exceeded |
| 500  | unexpected server error (logged, no stack trace leaked) |

---

## Guarantees from the server

* **Read-only.** No endpoint writes to any database table, places a broker
  order, or starts a background task.
* **No strategy module is imported.** Only `research.oi_lab.bias_tape` (read
  helpers) and `research.oi_lab.indices` (constants) are touched.
* **No overlap** with any existing route — mounted under `/api/public/v1/`.
* **Disabled by default.** With `PUBLIC_API_KEY` unset, the surface is
  effectively absent from the server.

## Expected client behavior

* Pin to `version: "1.0.0"`. On startup, call `/health`, assert the version,
  fail loud if it mismatches.
* Cache the latest-minute score for 20–60 seconds — the tape updates once a
  minute, so faster polling buys nothing.
* On HTTP 429: back off and retry with jitter.
* On HTTP 401: stop and alert — the key is invalid or the server deployment
  has the public API disabled.

## Versioning policy

A **non-breaking** change (new endpoint, new optional query param, new field in
a response) does **not** bump the URL version — the version string in `/health`
bumps the PATCH or MINOR number.

A **breaking** change (removed field, changed type, removed endpoint) requires
a new URL prefix (`/api/public/v2/`). The old prefix stays live for at least
30 days.
