"""
Settings-page backend. Two concerns:

1. **PIN unlock.** Bravo has no username/password layer, so /settings is
   gated by a shared ``ADMIN_PIN`` env var. Enter the PIN once per
   browser → a flag is written to the session cookie; subsequent writes
   to Kite credentials are allowed for that session.

2. **Kite API credentials.** Operator enters ``api_key`` + ``api_secret``.
   Secret is Fernet-encrypted at rest (``kite_api_secret_enc`` column).
   Reads never return the raw secret — only ``{has_secret: true/false}``
   and the first/last chars of the key.

Env vars kept as fallback (see ``app.zerodha_auth._resolve_creds``) so
nothing breaks if the DB is empty.
"""
from __future__ import annotations

import hmac
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import config, zerodha_auth
from app.auth import OPERATOR_USER_ID
from app.db import get_db, models
from app.encryption import decrypt_value, encrypt_value

router = APIRouter()
logger = logging.getLogger("api.admin")

_SESSION_FLAG = "admin_unlocked"


# ── unlock gate ───────────────────────────────────────────────────────────
def _require_admin(request: Request) -> None:
    """FastAPI dep. Any admin write must go through this."""
    if not request.session.get(_SESSION_FLAG):
        raise HTTPException(status_code=401, detail="admin not unlocked")


class UnlockBody(BaseModel):
    pin: str = Field(..., min_length=1, max_length=120)


@router.get("/status")
def admin_status(request: Request):
    """Lightweight probe used by /settings to decide which panel to show."""
    return {
        "enabled": bool(config.ADMIN_PIN),
        "unlocked": bool(request.session.get(_SESSION_FLAG)),
    }


@router.post("/unlock")
def unlock(body: UnlockBody, request: Request):
    """Compare submitted PIN to ``ADMIN_PIN`` in constant time; on match,
    flip the session flag. If ``ADMIN_PIN`` is unset, refuse — the
    operator must set it on Railway first."""
    if not config.ADMIN_PIN:
        raise HTTPException(
            status_code=503,
            detail="ADMIN_PIN not set on this deployment. Add it in Railway → Variables, then redeploy.",
        )
    ok = hmac.compare_digest(body.pin.strip(), config.ADMIN_PIN.strip())
    if not ok:
        logger.warning("admin unlock: bad PIN")
        raise HTTPException(status_code=401, detail="wrong PIN")
    request.session[_SESSION_FLAG] = True
    return {"unlocked": True}


@router.post("/lock")
def lock(request: Request):
    request.session.pop(_SESSION_FLAG, None)
    return {"unlocked": False}


# ── Kite credentials CRUD ─────────────────────────────────────────────────
def _mask_key(k: Optional[str]) -> str:
    if not k:
        return ""
    if len(k) <= 6:
        return "****"
    return f"{k[:3]}…{k[-3:]}"


def _get_or_create_settings(db: Session) -> models.UserSettings:
    row = (db.query(models.UserSettings)
             .filter(models.UserSettings.user_id == OPERATOR_USER_ID).first())
    if row is None:
        # Ensure the operator user row exists before taking a FK to it.
        if db.query(models.User).filter(models.User.id == OPERATOR_USER_ID).first() is None:
            db.add(models.User(id=OPERATOR_USER_ID, display_name="operator"))
            db.commit()
        row = models.UserSettings(user_id=OPERATOR_USER_ID)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


@router.get("/kite-credentials")
def read_credentials(request: Request, db: Session = Depends(get_db),
                     _: None = Depends(_require_admin)):
    row = (db.query(models.UserSettings)
             .filter(models.UserSettings.user_id == OPERATOR_USER_ID).first())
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
    # ``api_secret`` is write-only. If omitted or empty, the stored secret
    # is left untouched so the operator can rotate the key alone.
    api_secret: Optional[str] = Field(None, max_length=240)


@router.put("/kite-credentials")
def save_credentials(body: SaveCredsBody, db: Session = Depends(get_db),
                     _: None = Depends(_require_admin)):
    row = _get_or_create_settings(db)
    if body.api_key is not None:
        row.kite_api_key = body.api_key.strip() or None
    if body.api_secret:
        # Only overwrite if a non-empty secret was supplied — empty string
        # (or null) means "leave the existing secret alone".
        row.kite_api_secret_enc = encrypt_value(body.api_secret.strip())
    db.commit()
    db.refresh(row)
    # Rotation invalidates the cached KiteConnect instance so the next
    # /api/auth/login picks up the new key immediately.
    zerodha_auth.invalidate_kite_cache()
    logger.info("Kite credentials updated (api_key_set=%s, secret_set=%s)",
                bool(row.kite_api_key), bool(row.kite_api_secret_enc))
    return {
        "ok": True,
        "has_api_key": bool(row.kite_api_key),
        "has_secret": bool(row.kite_api_secret_enc),
    }


@router.delete("/kite-credentials")
def clear_credentials(db: Session = Depends(get_db),
                      _: None = Depends(_require_admin)):
    row = (db.query(models.UserSettings)
             .filter(models.UserSettings.user_id == OPERATOR_USER_ID).first())
    if row:
        row.kite_api_key = None
        row.kite_api_secret_enc = None
        db.commit()
    zerodha_auth.invalidate_kite_cache()
    return {"ok": True, "has_api_key": False, "has_secret": False}
