"""
FastAPI entry for quantflux-bravo.

Boots the app, verifies the upstream contract, starts a background loop that
ticks each engine at its own cadence, and serves the landing page at ``/``.
"""
from __future__ import annotations

import asyncio
import logging
import time
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app import account, config, engines
from app import quantflux_client as api
from app.broker import BROKER
from app.db import get_db_session, init_db
from app.routes.account_routes import router as account_router
from app.routes.admin_routes import router as admin_router
from app.routes.auth_routes import router as auth_router
from app.routes.engines_routes import router as engines_router
from app.routes.health_routes import router as health_router
from app.routes.score_routes import router as score_router
from app.routes.user_routes import router as user_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s | %(message)s",
)
logger = logging.getLogger("server")


# ── background loop ─────────────────────────────────────────────────────────
# Ticks every second; each engine is called only when it's due (based on its
# tick_interval_s). Matches QuantFlux's model so behaviour is predictable.
async def _engine_loop() -> None:
    await asyncio.sleep(3)  # let startup settle
    last_tick: dict[str, float] = {e.name: 0.0 for e in engines.ALL_ENGINES}
    loop = asyncio.get_running_loop()
    while True:
        try:
            await asyncio.sleep(1)
            now = time.time()
            for eng in engines.ALL_ENGINES:
                if now - last_tick[eng.name] < eng.tick_interval_s:
                    continue
                last_tick[eng.name] = now
                await loop.run_in_executor(None, eng.tick)
        except asyncio.CancelledError:
            logger.info("engine loop cancelled")
            break
        except Exception:
            logger.exception("engine loop error")
            await asyncio.sleep(5)


def _log_outbound_ip() -> None:
    """Print this deployment's outbound IP so the user can whitelist it for
    Account B's Zerodha API key."""
    for svc in ("https://api.ipify.org", "https://ifconfig.me/ip", "https://checkip.amazonaws.com"):
        try:
            with urllib.request.urlopen(svc, timeout=4) as r:
                ip = r.read().decode().strip()
                if ip:
                    logger.info("===== OUTBOUND IP: %s  (whitelist in Account B's Zerodha) =====", ip)
                    return
        except Exception:
            continue
    logger.warning("could not resolve outbound IP")


@asynccontextmanager
async def lifespan(_: FastAPI):
    logger.info("quantflux-bravo starting …")
    logger.info("config: %s", config.summary())
    # DB first — if it's unreachable we want to crash loud at boot, not on
    # the first write. Phase C.3+ engines depend on these tables existing.
    init_db()
    logger.info("[LIFESPAN] Database tables verified / created.")
    # If ANY user signed in today already, hydrate BROKER from the most
    # recent stored token so engines can place live orders without waiting
    # for a fresh browser sign-in. (Multi-user note: BROKER is a singleton;
    # per-user engine isolation is a later phase.)
    try:
        from app import zerodha_auth
        db = get_db_session()
        try:
            pair = zerodha_auth.any_valid_today_token(db)
            if pair:
                uid, tok = pair
                BROKER.connect(tok, zerodha_auth.api_key_for(db, uid))
                logger.info("[LIFESPAN] Broker connected from stored token (user_id=%s).", uid)
            else:
                logger.info("[LIFESPAN] No access token for today — broker idle until a user signs in.")
        finally:
            db.close()
    except Exception as exc:
        logger.warning("[LIFESPAN] Broker auto-connect skipped: %s", exc)
    try:
        _log_outbound_ip()
    except Exception as exc:
        logger.warning("outbound IP lookup failed: %s", exc)
    try:
        api.check_version_on_boot()
    except Exception as exc:
        logger.warning("upstream check failed: %s", exc)

    tasks = [asyncio.create_task(_engine_loop()), asyncio.create_task(account.capture_loop())]
    logger.info("ready")
    yield
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    api.close()
    logger.info("shut down")


# ── app ─────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="quantflux-bravo",
    description="Automated trading on Account B, consuming scores from QuantFlux.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=config.CORS_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
)
# Session cookie for Zerodha-OAuth-bound sessions. ``https_only`` is on
# because Railway serves the app over TLS; locally the browser sends it
# over http://localhost too (loopback exception).
app.add_middleware(
    SessionMiddleware,
    secret_key=config.SECRET_KEY,
    session_cookie="bravo_session",
    same_site="lax",
    https_only=not config.APP_URL.startswith("http://localhost"),
    max_age=60 * 60 * 14,  # 14 h — covers one trading day + a bit of slack
)

app.include_router(health_router, prefix="/api", tags=["Health"])
app.include_router(user_router, prefix="/api/user", tags=["User"])
app.include_router(auth_router, prefix="/api/auth", tags=["Auth"])
app.include_router(account_router, prefix="/api/account", tags=["Account"])
app.include_router(admin_router, prefix="/api/admin", tags=["Admin"])
app.include_router(score_router, prefix="/api/score", tags=["Score"])
app.include_router(engines_router, prefix="/api/engines", tags=["Engines"])


# ── pages ───────────────────────────────────────────────────────────────────
# "/" is the public landing page; every signed-in page is the React app built
# from frontend/ (the Dockerfile runs that build).
FRONTEND_DIST = config.BASE_DIR / "frontend" / "dist"

app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)), name="static")
app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets"), check_dir=False), name="assets")


@app.get("/")
def root() -> FileResponse:
    return FileResponse(config.STATIC_DIR / "index.html")


@app.get("/oi-xray")
def old_oi_page() -> RedirectResponse:
    return RedirectResponse("/index-strategy/oi-lab")


@app.get("/dashboard")
@app.get("/index-strategy/oi-lab")
@app.get("/history")
@app.get("/settings")
def react_app():
    index = FRONTEND_DIST / "index.html"
    if not index.exists():
        return HTMLResponse("Frontend not built. Run: cd frontend && npm ci && npm run build", status_code=503)
    # Asset filenames are hashed, so only the HTML must never be cached.
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
