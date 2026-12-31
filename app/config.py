"""
Config loader for quantflux-bravo.

Single source of truth for env vars. Everything reads from here; nothing
reads `os.environ` directly, so a missing var fails loud at startup instead
of silently at the first request.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

# Load .env from project root (one level above app/)
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env(name: str, default: Optional[str] = None, required: bool = False) -> str:
    v = (os.getenv(name) or "").strip()
    if not v:
        if required:
            raise RuntimeError(
                f"Required env var {name!r} is not set. "
                f"See .env.example for the full list."
            )
        return default or ""
    return v


def _bool(name: str, default: bool = False) -> bool:
    raw = _env(name, "true" if default else "false").lower()
    return raw in ("1", "true", "yes", "on")


# ── Upstream: QuantFlux public API ─────────────────────────────────────────
QUANTFLUX_API_URL = _env("QUANTFLUX_API_URL").rstrip("/")
QUANTFLUX_API_KEY = _env("QUANTFLUX_API_KEY")
QUANTFLUX_API_VERSION = "1.0.0"  # pin the contract
QUANTFLUX_TIMEOUT_S = float(_env("QUANTFLUX_TIMEOUT_S", "10"))

# ── Database ───────────────────────────────────────────────────────────────
_db = _env("DATABASE_URL", "sqlite:///./data/bravo.db")
if _db.startswith("postgres://"):  # Railway gives postgres://, SA wants postgresql://
    _db = _db.replace("postgres://", "postgresql://", 1)
if _db.startswith("postgresql://"):
    _db = _db.replace("postgresql://", "postgresql+psycopg2://", 1)
DATABASE_URL = _db

# ── Zerodha (Account B) — fallback only ────────────────────────────────────
# These are kept for backward compat / bootstrapping. The authoritative
# source is the UserSettings row in Postgres (edited via /settings), so the
# user can rotate the API secret without a Railway redeploy. When both are
# present, the DB wins.
KITE_API_KEY = _env("KITE_API_KEY")
KITE_API_SECRET = _env("KITE_API_SECRET")
KITE_REDIRECT_URL = _env("KITE_REDIRECT_URL", "http://localhost:8000/api/auth/callback")

# ── Auth ───────────────────────────────────────────────────────────────────
SECRET_KEY = _env("SECRET_KEY", "change-me-in-production")
# The one user who approves others and decides what they see. Set on the server only,
# so nobody can become admin from the website.
ADMIN_USERNAME = _env("ADMIN_USERNAME").lower()
# Unlocks /settings. Required to edit Kite credentials in the UI. If unset,
# the settings page refuses to load — the operator must set a PIN on
# Railway and re-deploy once. Thereafter, PIN entry happens in the browser
# and credential changes don't need another redeploy.
ADMIN_PIN = _env("ADMIN_PIN")

# ── Trading gates — both must be true to send a live order ────────────────
PAPER_TRADE = _bool("PAPER_TRADE", True)
TRADING_ENABLED = _bool("TRADING_ENABLED", False)

# Market closures the built-in calendar does not know yet: "2027-08-16,2028-01-26"
MARKET_HOLIDAYS_EXTRA = {date.fromisoformat(d.strip()) for d in _env("MARKET_HOLIDAYS_EXTRA").split(",") if d.strip()}

# ── Server ─────────────────────────────────────────────────────────────────
PORT = int(_env("PORT", "8000"))
APP_URL = _env("APP_URL", "http://localhost:8000")
CORS_ORIGIN_REGEX = _env(
    "CORS_ORIGIN_REGEX",
    r"https?://(localhost|127\.0\.0\.1)(:\d+)?|https://.*\.up\.railway\.app",
)

# ── Paths ──────────────────────────────────────────────────────────────────
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR = BASE_DIR / "app" / "static"


def summary() -> dict:
    """Safe-to-log view of the current config — secrets masked."""
    def mask(v: str) -> str:
        if not v:
            return ""
        if len(v) <= 8:
            return "****"
        return f"{v[:4]}…{v[-4:]}"
    return {
        "upstream": {
            "url": QUANTFLUX_API_URL or "(unset)",
            "key": mask(QUANTFLUX_API_KEY),
            "version_pinned": QUANTFLUX_API_VERSION,
            "timeout_s": QUANTFLUX_TIMEOUT_S,
        },
        "zerodha_account_b_env_fallback": {
            "api_key": mask(KITE_API_KEY),
            "has_secret": bool(KITE_API_SECRET),
        },
        "admin_pin_set": bool(ADMIN_PIN),
        "trading": {
            "paper_trade": PAPER_TRADE,
            "trading_enabled": TRADING_ENABLED,
        },
        "db_scheme": DATABASE_URL.split("://", 1)[0] if "://" in DATABASE_URL else "?",
        "port": PORT,
    }
