"""Dashboard summary and trade history for the signed-in user. Read-only."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import account, auth
from app.db import get_db

router = APIRouter()
logger = logging.getLogger("api.account")


@router.get("/summary")
def summary(user_id: int = Depends(auth.require_user), db: Session = Depends(get_db)) -> dict:
    return account.summary(db, user_id)


@router.get("/history")
def history(user_id: int = Depends(auth.require_user), db: Session = Depends(get_db)) -> list[dict]:
    try:
        account.capture_today(db, user_id)
    except Exception as exc:
        db.rollback()
        logger.warning("history: today's orders not captured for user %s: %s", user_id, exc)
    return account.history(db, user_id)
