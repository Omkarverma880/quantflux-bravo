"""
Zerodha OAuth, per-user. Multi-user port of
``../quantflux/core/auth.py::UserZerodhaAuth``.

Each user has their own:
  * ``user_settings`` row with Kite API key (plain) + API secret (encrypted)
  * ``zerodha_session`` rows, one per login day

The OAuth callback is matched to a user by the signed session cookie, never
by a user id in the URL, which anyone could edit.

NOTE on BROKER: for this phase BROKER is still a process-level singleton,
so completing an OAuth for user X reconnects BROKER against X's token.
Trading engines therefore run against whoever OAuth'd most recently.
Per-user engine isolation is deliberately deferred to a later phase.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Optional, Tuple

from sqlalchemy.orm import Session

from app import config
from app.db import models
from app.encryption import decrypt_value

logger = logging.getLogger("zerodha_auth")

# One KiteConnect per (user_id, api_key) — rebuilt when key rotates.
_kite_by_user: dict[int, tuple[str, object]] = {}


def _user_settings(db: Session, user_id: int) -> Optional[models.UserSettings]:
    return (db.query(models.UserSettings)
              .filter(models.UserSettings.user_id == user_id).first())


def _resolve_creds(db: Session, user_id: int) -> Tuple[str, str]:
    """Return (api_key, api_secret) for ``user_id``.

    Resolution order per user:
      1. ``user_settings.kite_api_key`` / ``kite_api_secret_enc`` (if set)
      2. ``KITE_API_KEY`` / ``KITE_API_SECRET`` env fallback (shared)

    Raises ``RuntimeError`` with a user-friendly reason if either half
    is still missing after both sources.
    """
    row = _user_settings(db, user_id)
    api_key = (row.kite_api_key if row and row.kite_api_key else "") or config.KITE_API_KEY
    api_secret_src = (row.kite_api_secret_enc if row and row.kite_api_secret_enc else "")
    api_secret = decrypt_value(api_secret_src) if api_secret_src else config.KITE_API_SECRET
    if not api_key:
        raise RuntimeError(
            "Kite API key is not set for this account. Open Settings and save "
            "your Kite API key."
        )
    if not api_secret:
        raise RuntimeError(
            "Kite API secret is not set for this account. Open Settings and save "
            "your Kite API secret."
        )
    return api_key, api_secret


def _kite(db: Session, user_id: int):
    """Return the KiteConnect instance for this user, rebuilding it if
    their API key has rotated since the cached one."""
    api_key, _ = _resolve_creds(db, user_id)
    cached = _kite_by_user.get(user_id)
    if cached and cached[0] == api_key:
        return cached[1]
    from kiteconnect import KiteConnect  # local import keeps boot cheap
    inst = KiteConnect(api_key=api_key)
    _kite_by_user[user_id] = (api_key, inst)
    return inst


def invalidate_kite_cache(user_id: Optional[int] = None) -> None:
    """Drop the cached KiteConnect for a user (or everyone). Call after a
    Settings save so the next login/complete picks up fresh credentials."""
    global _kite_by_user
    if user_id is None:
        _kite_by_user.clear()
    else:
        _kite_by_user.pop(user_id, None)


# ── session queries ──────────────────────────────────────────────────
def today_token(db: Session, user_id: int) -> Optional[str]:
    sess = (db.query(models.ZerodhaSession)
              .filter(models.ZerodhaSession.user_id == user_id,
                      models.ZerodhaSession.login_date == date.today())
              .first())
    return sess.access_token if sess else None


def api_key_for(db: Session, user_id: int) -> str:
    return _resolve_creds(db, user_id)[0]


def kite_for_user(db: Session, user_id: int):
    """KiteConnect authenticated with today's token, or ``None`` if the user
    has not connected Zerodha today."""
    token = today_token(db, user_id)
    if not token:
        return None
    from kiteconnect import KiteConnect
    return KiteConnect(api_key=api_key_for(db, user_id), access_token=token)


def any_valid_today_token(db: Session) -> Optional[tuple[int, str]]:
    """Return ``(user_id, token)`` for the first user with a valid token
    today, or ``None``. Used by lifespan broker reconnect."""
    sess = (db.query(models.ZerodhaSession)
              .filter(models.ZerodhaSession.login_date == date.today())
              .order_by(models.ZerodhaSession.id.desc())
              .first())
    return (sess.user_id, sess.access_token) if sess else None


def is_authenticated(db: Session, user_id: int) -> bool:
    return today_token(db, user_id) is not None


# ── OAuth flow ───────────────────────────────────────────────────────
def login_url(db: Session, user_id: int) -> str:
    """Kite consent URL. The callback identifies the user by session cookie."""
    return _kite(db, user_id).login_url()


def complete_login(db: Session, user_id: int, request_token: str) -> dict:
    """Exchange a Kite ``request_token`` for an access token, upsert
    today's session row, update the user's Zerodha profile fields."""
    _, api_secret = _resolve_creds(db, user_id)
    sess_data = _kite(db, user_id).generate_session(request_token, api_secret=api_secret)
    access_token = sess_data["access_token"]
    _kite(db, user_id).set_access_token(access_token)

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if user is None:
        raise RuntimeError(f"User id {user_id} not found")

    zuid = sess_data.get("user_id")
    zname = sess_data.get("user_name")
    if zuid:
        user.zerodha_user_id = str(zuid)
    if zname:
        user.zerodha_user_name = str(zname)
    user.is_onboarded = True

    existing = (db.query(models.ZerodhaSession)
                  .filter(models.ZerodhaSession.user_id == user_id,
                          models.ZerodhaSession.login_date == date.today())
                  .first())
    if existing:
        existing.access_token = access_token
        existing.created_at = datetime.now(timezone.utc)
    else:
        db.add(models.ZerodhaSession(
            user_id=user_id,
            access_token=access_token,
            login_date=date.today(),
        ))
    db.commit()
    logger.info("Zerodha OAuth complete for app_user=%s zerodha_user=%s",
                user.username or user_id, user.zerodha_user_id)
    return {
        "access_token": access_token,
        "zerodha_user_id": user.zerodha_user_id,
        "zerodha_user_name": user.zerodha_user_name,
    }


def logout(db: Session, user_id: int) -> None:
    db.query(models.ZerodhaSession).filter(
        models.ZerodhaSession.user_id == user_id,
        models.ZerodhaSession.login_date == date.today(),
    ).delete()
    db.commit()
    invalidate_kite_cache(user_id)


def profile_summary(db: Session, user_id: int) -> Optional[dict]:
    u = db.query(models.User).filter(models.User.id == user_id).first()
    if not u or not u.zerodha_user_id:
        return None
    return {
        "zerodha_user_id": u.zerodha_user_id,
        "zerodha_user_name": u.zerodha_user_name,
    }
