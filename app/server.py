"""
FastAPI entry for quantflux-bravo.

Boots the app, verifies the upstream contract, starts a background loop that
ticks each engine at its own cadence, and serves the landing page at ``/``.
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app import access, account, auth, config, outbound_ip
from app import quantflux_client as api
from app.db import get_db_session, init_db
from app.engines import runner
from app.routes.account_routes import router as account_router
from app.routes.admin_routes import router as admin_router
from app.routes.auth_routes import router as auth_router
from app.routes.engines_routes import router as engines_router
from app.routes.gap_score_orb_routes import router as orb_router
from app.routes.health_routes import router as health_router
from app.routes.oi_autotrade_routes import router as auto_trade_router
from app.routes.premium_pulse_routes import router as pulse_router
from app.routes.scalper_routes import router as scalper_router
from app.routes.score_routes import router as score_router
from app.routes.user_routes import router as user_router
from app.routes.users_routes import router as users_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s | %(message)s",
)
logger = logging.getLogger("server")


def _log_outbound_ip() -> None:
    found = outbound_ip.lookup()
    if found:
        logger.info("===== OUTBOUND IP: %s  (whitelist in Account B's Zerodha; also at /api/outbound-ip) =====",
                    ", ".join(found["outbound_ips"]))
    else:
        logger.warning("could not resolve outbound IP")


@asynccontextmanager
async def lifespan(_: FastAPI):
    logger.info("quantflux-bravo starting …")
    logger.info("config: %s", config.summary())
    # DB first — if it's unreachable we want to crash loud at boot, not on
    # the first write. Phase C.3+ engines depend on these tables existing.
    init_db()
    logger.info("[LIFESPAN] Database tables verified / created.")
    runner.ensure_all_settings()
    db = get_db_session()
    try:
        access.check_on_boot(db)
    finally:
        db.close()
    try:
        _log_outbound_ip()
    except Exception as exc:
        logger.warning("outbound IP lookup failed: %s", exc)
    try:
        api.check_version_on_boot()
    except Exception as exc:
        logger.warning("upstream check failed: %s", exc)

    tasks = [asyncio.create_task(c) for c in (
        runner.loop(runner.sync_tape_once, 10),
        runner.loop(runner.run_engines_once, 1),
        runner.loop(runner.run_premium_pulse_once, 1, idle=runner.PULSE.close_feeds),
        account.capture_loop(),
    )]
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

TRADING, SCORE = [Depends(auth.needs("trading"))], [Depends(auth.needs("score"))]

app.include_router(health_router, prefix="/api", tags=["Health"])
app.include_router(user_router, prefix="/api/user", tags=["User"])
app.include_router(auth_router, prefix="/api/auth", tags=["Auth"])
app.include_router(account_router, prefix="/api/account", tags=["Account"], dependencies=TRADING)
app.include_router(admin_router, prefix="/api/admin", tags=["Admin"])
app.include_router(users_router, prefix="/api/admin/users", tags=["Users"])
app.include_router(score_router, prefix="/api/score", tags=["Score"], dependencies=SCORE)
app.include_router(engines_router, prefix="/api/engines", tags=["Engines"], dependencies=TRADING)
app.include_router(auto_trade_router, prefix="/api/index-strategy/oi-lab/autotrade", tags=["Auto Trade"], dependencies=TRADING)
app.include_router(scalper_router, prefix="/api/index-strategy/oi-lab/scalper", tags=["Scalper"], dependencies=TRADING)
app.include_router(orb_router, prefix="/api/index-strategy/gap-score-orb", tags=["ORB"], dependencies=TRADING)
app.include_router(pulse_router, prefix="/api/index-strategy/premium-pulse", tags=["Premium Pulse"], dependencies=TRADING)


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
@app.get("/index-strategy/premium-pulse")
@app.get("/history")
@app.get("/settings")
@app.get("/users")
def react_app():
    index = FRONTEND_DIST / "index.html"
    if not index.exists():
        return HTMLResponse("Frontend not built. Run: cd frontend && npm ci && npm run build", status_code=503)
    # Asset filenames are hashed, so only the HTML must never be cached.
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
