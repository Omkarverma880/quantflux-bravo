"""
Settings-page backend — per user.

The ADMIN_PIN gate from the single-op phase is gone; every endpoint
requires an app session cookie (see ``app.auth.require_user``). Each
user manages their own Kite API credentials in their own ``user_settings``
row; one user's keys never affect another user's.

Endpoints
  GET    /api/admin/status               — for backward compatibility
  POST   /api/admin/unlock               — no-op (returns {unlocked:true})
  POST   /api/admin/lock                 — no-op (returns {unlocked:false})
  GET    /api/admin/kite-credentials     — read (masked key, has_secret, source)
  PUT    /api/admin/kite-credentials     — write (secret is write-only)
  DELETE /api/admin/kite-credentials     — clear the user's row
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import auth, config, zerodha_auth
from app.db import get_db, models
from app.encryption import encrypt_value

router = APIRouter()
logger = logging.getLogger("api.admin")


# ── legacy unlock/status endpoints — kept so the old settings.html still
# boots, but the real gate is now the app session cookie. ────────────────
@router.get("/status")
def admin_status(request: Request):
    return {
        "enabled": True,
        "unlocked": auth.current_user_id(request) is not None,
        "auth_mode": "user_session",
    }


class UnlockBody(BaseModel):
    pin: str = Field(..., min_length=1, max_length=120)


@router.post("/unlock")
def unlock(_: UnlockBody, request: Request):
    """No-op in multi-user mode: the real unlock is the user sign-in."""
    uid = auth.current_user_id(request)
    return {"unlocked": uid is not None, "auth_mode": "user_session"}


@router.post("/lock")
def lock(request: Request):
    # Lock = app logout.
    auth.logout_session(request)
    return {"unlocked": False}


# ── Kite credentials CRUD — per signed-in user ───────────────────────────
def _mask_key(k: Optional[str]) -> str:
    if not k:
        return ""
    if len(k) <= 6:
        return "****"
    return f"{k[:3]}…{k[-3:]}"


def _get_or_create_settings(db: Session, user_id: int) -> models.UserSettings:
    row = (db.query(models.UserSettings)
             .filter(models.UserSettings.user_id == user_id).first())
    if row is None:
        row = models.UserSettings(user_id=user_id)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


@router.get("/kite-credentials")
def read_credentials(user_id: int = Depends(auth.require_user), _: None = Depends(auth.needs("trading")),
                     db: Session = Depends(get_db)):
    row = (db.query(models.UserSettings)
             .filter(models.UserSettings.user_id == user_id).first())
    api_key = row.kite_api_key if row and row.kite_api_key else config.KITE_API_KEY
    has_secret = bool(
        (row.kite_api_secret_enc if row and row.kite_api_secret_enc else "")
        or config.KITE_API_SECRET
    )
    source = "db" if (row and (row.kite_api_key or row.kite_api_secret_enc)) else (
        "env" if (config.KITE_API_KEY or config.KITE_API_SECRET) else "unset"
    )
    return {
        "api_key_masked": _mask_key(api_key),
        "has_api_key": bool(api_key),
        "has_secret": has_secret,
        "source": source,
        "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
    }


class SaveCredsBody(BaseModel):
    api_key: Optional[str] = Field(None, max_length=120)
    api_secret: Optional[str] = Field(None, max_length=240)


@router.put("/kite-credentials")
def save_credentials(body: SaveCredsBody,
                     user_id: int = Depends(auth.require_user), _: None = Depends(auth.needs("trading")),
                     db: Session = Depends(get_db)):
    row = _get_or_create_settings(db, user_id)
    # Blank means "unchanged"; removing credentials is what DELETE is for.
    if body.api_key and body.api_key.strip():
        row.kite_api_key = body.api_key.strip()
    if body.api_secret and body.api_secret.strip():
        row.kite_api_secret_enc = encrypt_value(body.api_secret.strip())
    db.commit()
    db.refresh(row)
    zerodha_auth.invalidate_kite_cache(user_id)
    logger.info("Kite credentials updated for user_id=%s (api_key_set=%s, secret_set=%s)",
                user_id, bool(row.kite_api_key), bool(row.kite_api_secret_enc))
    return {
        "ok": True,
        "has_api_key": bool(row.kite_api_key),
        "has_secret": bool(row.kite_api_secret_enc),
    }


@router.delete("/kite-credentials")
def clear_credentials(user_id: int = Depends(auth.require_user), _: None = Depends(auth.needs("trading")),
                      db: Session = Depends(get_db)):
    row = (db.query(models.UserSettings)
             .filter(models.UserSettings.user_id == user_id).first())
    if row:
        row.kite_api_key = None
        row.kite_api_secret_enc = None
        db.commit()
    zerodha_auth.invalidate_kite_cache(user_id)
    return {"ok": True, "has_api_key": False, "has_secret": False}
