"""
Zerodha OAuth for Account B — single-operator port of
``../quantflux/core/auth.py::UserZerodhaAuth``.

Simplifications vs. the reference (deliberate, documented):

* No per-user API key storage. Bravo reads ``KITE_API_KEY`` and
  ``KITE_API_SECRET`` from env; there is only one operator.
* No Fernet encryption of the access token. The DB is private, the token
  rotates daily, and adding encryption here is scope for a later phase.
  Still: never log the token value.
* No ``redirect_params`` trick to encode a user id — one operator, so the
  callback always resolves to ``OPERATOR_USER_ID``.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Optional, Tuple

from sqlalchemy.orm import Session

from app import config
from app.auth import OPERATOR_USER_ID
from app.db import models
from app.encryption import decrypt_value

logger = logging.getLogger("zerodha_auth")

# KiteConnect singleton + the api_key it was built with. If the operator
# rotates the API key in /settings, the key changes and we rebuild.
_kite_singleton = None
_kite_cached_key: Optional[str] = None


def _resolve_creds(db: Session) -> Tuple[str, str]:
    """Return (api_key, api_secret), DB first, env as fallback.

    Raises RuntimeError with a human-readable reason if neither source
    has both halves — the browser then sees the exact missing piece.
    """
    row = (db.query(models.UserSettings)
             .filter(models.UserSettings.user_id == OPERATOR_USER_ID).first())
    api_key = (row.kite_api_key if row and row.kite_api_key else "") or config.KITE_API_KEY
    api_secret_src = (row.kite_api_secret_enc if row and row.kite_api_secret_enc else "")
    api_secret = decrypt_value(api_secret_src) if api_secret_src else config.KITE_API_SECRET
    if not api_key:
        raise RuntimeError(
            "KITE_API_KEY is not set. Open /settings, unlock with your ADMIN_PIN, "
            "and save Account B's Kite API key."
        )
    if not api_secret:
        raise RuntimeError(
            "KITE_API_SECRET is not set. Open /settings, unlock with your ADMIN_PIN, "
            "and save Account B's Kite API secret."
        )
    return api_key, api_secret


def _kite(db: Session):
    """Return the KiteConnect instance for the current API key. Rebuilds
    the singleton if the key changed (rotation in /settings)."""
    global _kite_singleton, _kite_cached_key
    api_key, _ = _resolve_creds(db)
    if _kite_singleton is None or _kite_cached_key != api_key:
        from kiteconnect import KiteConnect  # local import; keeps boot cheap
        _kite_singleton = KiteConnect(api_key=api_key)
        _kite_cached_key = api_key
    return _kite_singleton


def invalidate_kite_cache() -> None:
    """Call after /settings writes a new API key so the next login_url /
    complete_login picks it up without a process restart."""
    global _kite_singleton, _kite_cached_key
    _kite_singleton = None
    _kite_cached_key = None


def _ensure_operator(db: Session) -> models.User:
    u = db.query(models.User).filter(models.User.id == OPERATOR_USER_ID).first()
    if u is None:
        u = models.User(id=OPERATOR_USER_ID, display_name="operator")
        db.add(u)
        db.commit()
        db.refresh(u)
    return u


def today_token(db: Session) -> Optional[str]:
    """Return today's access token for the operator, or None if we haven't
    signed in yet today. Kite tokens expire at ~6 AM IST, so each trading
    day needs a fresh OAuth."""
    sess = (
        db.query(models.ZerodhaSession)
        .filter(
            models.ZerodhaSession.user_id == OPERATOR_USER_ID,
            models.ZerodhaSession.login_date == date.today(),
        )
        .first()
    )
    return sess.access_token if sess else None


def is_authenticated(db: Session) -> bool:
    return today_token(db) is not None


def login_url(db: Session) -> str:
    """URL the browser should navigate to for the Kite OAuth consent screen."""
    return _kite(db).login_url()


def complete_login(db: Session, request_token: str) -> dict:
    """Exchange a Kite ``request_token`` for an access token, upsert today's
    session row, and update the operator's Zerodha profile fields.

    Returns the profile dict so the caller can connect the broker and render
    a confirmation. The token itself is also returned (callers that want to
    hand it to the broker should not have to re-query the DB).
    """
    _, api_secret = _resolve_creds(db)
    sess_data = _kite(db).generate_session(request_token, api_secret=api_secret)
    access_token = sess_data["access_token"]
    _kite(db).set_access_token(access_token)

    u = _ensure_operator(db)
    # Kite's generate_session returns user_id / user_name on success — save
    # them for display on the landing page.
    zuid = sess_data.get("user_id")
    zname = sess_data.get("user_name")
    if zuid:
        u.zerodha_user_id = str(zuid)
    if zname:
        u.zerodha_user_name = str(zname)

    existing = (
        db.query(models.ZerodhaSession)
        .filter(
            models.ZerodhaSession.user_id == OPERATOR_USER_ID,
            models.ZerodhaSession.login_date == date.today(),
        )
        .first()
    )
    if existing:
        existing.access_token = access_token
        existing.created_at = datetime.now(timezone.utc)
    else:
        db.add(models.ZerodhaSession(
            user_id=OPERATOR_USER_ID,
            access_token=access_token,
            login_date=date.today(),
        ))
    db.commit()
    # Intentionally do NOT log the token.
    logger.info("Zerodha OAuth complete for user_id=%s name=%s",
                u.zerodha_user_id, u.zerodha_user_name)
    return {
        "access_token": access_token,
        "zerodha_user_id": u.zerodha_user_id,
        "zerodha_user_name": u.zerodha_user_name,
    }


def logout(db: Session) -> None:
    db.query(models.ZerodhaSession).filter(
        models.ZerodhaSession.user_id == OPERATOR_USER_ID,
        models.ZerodhaSession.login_date == date.today(),
    ).delete()
    db.commit()
    invalidate_kite_cache()


def profile_summary(db: Session) -> Optional[dict]:
    """Small dict for ``/api/auth/status`` UI — never contains the token."""
    u = db.query(models.User).filter(models.User.id == OPERATOR_USER_ID).first()
    if not u or not u.zerodha_user_id:
        return None
    return {
        "zerodha_user_id": u.zerodha_user_id,
        "zerodha_user_name": u.zerodha_user_name,
    }
