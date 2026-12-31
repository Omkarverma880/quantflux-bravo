"""The admin's Users page: approve, block, and choose what each person sees."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import access, auth
from app.db import get_db, models

router = APIRouter()
logger = logging.getLogger("access")


def _utc(value: Optional[datetime]) -> Optional[str]:
    return value.replace(tzinfo=None).isoformat(timespec="seconds") + "Z" if value else None


def _row(db: Session, u: models.User) -> dict:
    return {
        "id": u.id, "username": u.username, "email": u.email, "full_name": u.full_name,
        "zerodha_user_name": u.zerodha_user_name, "joined": _utc(u.created_at), "last_seen": _utc(u.last_seen_at),
        "is_admin": access.is_admin(u), "status": access.status(u), "sections": access.sections(u),
        "open_positions": access.open_positions(db, u.id),
    }


@router.get("")
def users(_: models.User = Depends(auth.require_admin), db: Session = Depends(get_db)) -> dict:
    rows = [_row(db, u) for u in db.query(models.User).order_by(models.User.id.desc())]
    return {"sections": access.SECTIONS, "users": rows}


class AccessBody(BaseModel):
    status: Literal["pending", "approved", "blocked"]
    sections: list[str] = []


@router.put("/{user_id}")
def set_access(user_id: int, body: AccessBody, admin: models.User = Depends(auth.require_admin),
               db: Session = Depends(get_db)) -> dict:
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if user is None:
        raise HTTPException(404, "No such user.")
    if access.is_admin(user):
        raise HTTPException(409, "The admin always has full access.")
    unknown = set(body.sections) - set(access.SECTIONS)
    if unknown:
        raise HTTPException(422, f"Unknown section: {', '.join(sorted(unknown))}")
    user.status = body.status
    # The engines share the OI Lab page with the score.
    wanted = set(body.sections) | ({"score"} if "trading" in body.sections else set())
    user.access = sorted(wanted) if body.status == access.APPROVED else []
    db.commit()
    if not access.may_trade(user):
        access.stop_entries(db, user.id)
    logger.info("admin %s set user %s to %s %s", admin.id, user.id, user.status, user.access)
    return _row(db, user)
