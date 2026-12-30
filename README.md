# quantflux-bravo

Sibling of [QuantFlux](https://github.com/Omkarverma880/quantflux) that runs
automated trading on a **second Zerodha account** without duplicating
QuantFlux's score-computing code.

- Reads OI X-Ray bias scores from QuantFlux via `GET /api/public/v1/*`
- Runs its own Auto Trade / Scalper / ORB engines against **Account B**
- Deploys to its own Railway service → gets its own static outbound IP → the
  second Zerodha API key can whitelist it independently

Not a fork. QuantFlux stays the source of truth for scores and historical
data; this app is a thin consumer + Account-B broker.

## Status

Scaffold. The engine ports are stubs — real logic comes next. See
[docs/architecture.md](docs/architecture.md) for the full picture.

## Run locally

```bash
python -m venv .venv
.venv\Scripts\activate       # Windows
# source .venv/bin/activate  # macOS/Linux
pip install -r requirements.txt
cp .env.example .env         # fill in QUANTFLUX_API_URL and QUANTFLUX_API_KEY
uvicorn app.server:app --reload
```

Then open <http://localhost:8000/> for the landing page or <http://localhost:8000/api/health>
to verify the service is up.

## Deploy to Railway

1. Push this repo to GitHub.
2. Railway → New Project → Deploy from GitHub → pick this repo.
3. Set env vars from `.env.example`. Point `QUANTFLUX_API_URL` at your QuantFlux
   deployment; set `QUANTFLUX_API_KEY` to the key you created in QuantFlux's
   `PUBLIC_API_KEY` env var.
4. Note Railway's static outbound IP for this service (shown in deploy logs
   as `[LIFESPAN] OUTBOUND IP:` once the lifespan hook ships).
5. Whitelist that IP in **Account B's** Zerodha developer console.

## Repo layout

```
quantflux-bravo/
├── app/
│   ├── server.py             FastAPI entry
│   ├── config.py             env settings loader
│   ├── quantflux_client.py   HTTP client for /api/public/v1/*
│   ├── broker.py             Zerodha wrapper for Account B
│   ├── routes/               API routes (health, scores proxy, engines status)
│   ├── engines/              Auto Trade / Scalper / ORB stubs
│   └── static/
│       └── index.html        landing page
├── docs/
│   ├── architecture.md       why two apps, data flow
│   ├── public-api-contract.md  frozen copy of QuantFlux's contract
│   └── strategy-rules.md     engine semantics, shared between accounts
└── tests/
```

## Related

- Upstream app: [quantflux](https://github.com/Omkarverma880/quantflux)
- Upstream public-API contract: `../quantflux/docs/public-api.md` (copied in
  `docs/public-api-contract.md`)
