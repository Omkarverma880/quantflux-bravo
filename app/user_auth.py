"""
Multi-user account helpers for quantflux-bravo.

Password hashing with ``bcrypt`` (per-password salts, cost factor 12).
Account creation + lookup + authentication. Mirrors the semantics of
``../quantflux/core/auth.py`` (the ``hash_password`` / ``verify_password``
/ ``authenticate_user`` triple) without importing from it.

Rules enforced at this layer (also surfaced as HTTP 400 at the API):

* Username: 3–50 chars, trimmed, lowercased.
* Email: must contain ``@`` and a ``.`` — no heavier validator for v1.
* Password: at least 6 chars.
* Username and email are unique across the ``users`` table.
"""
from __future__ import annotations

import logging
import re
from typing import Optional

import bcrypt
from sqlalchemy.orm import Session

from app import access, config
from app.db import models

logger = logging.getLogger("user_auth")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ── password hashing ─────────────────────────────────────────────────
def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(pw: str, hashed: Optional[str]) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(pw.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


# ── validation ───────────────────────────────────────────────────────
def _norm_username(u: str) -> str:
    return (u or "").strip().lower()


def _norm_email(e: str) -> str:
    return (e or "").strip().lower()


def validate_register(username: str, email: str, password: str) -> tuple[str, str]:
    u = _norm_username(username)
    e = _norm_email(email)
    if len(u) < 3 or len(u) > 50:
        raise ValueError("Username must be between 3 and 50 characters.")
    if not _EMAIL_RE.match(e) or len(e) > 255:
        raise ValueError("Email looks invalid.")
    if "@" in u:
        raise ValueError("Username cannot contain @.")
    if len(password) < 6 or len(password) > 200:
        raise ValueError("Password must be at least 6 characters.")
    return u, e


# ── CRUD ─────────────────────────────────────────────────────────────
def get_by_id(db: Session, user_id: int) -> Optional[models.User]:
    return db.query(models.User).filter(models.User.id == user_id).first()


def get_by_username(db: Session, username: str) -> Optional[models.User]:
    u = _norm_username(username)
    return db.query(models.User).filter(models.User.username == u).first()


def get_by_username_or_email(db: Session, identifier: str) -> Optional[models.User]:
    s = (identifier or "").strip().lower()
    return (db.query(models.User)
              .filter((models.User.username == s) | (models.User.email == s))
              .first())


def create_user(db: Session, username: str, email: str, password: str,
                full_name: str = "") -> models.User:
    u, e = validate_register(username, email, password)
    if config.ADMIN_USERNAME in (u, e) and db.query(models.User.id).first() is not None:
        # Otherwise a misspelled ADMIN_USERNAME could be claimed by a stranger.
        raise ValueError("That username is already taken.")
    if get_by_username(db, u) is not None:
        raise ValueError("That username is already taken.")
    if db.query(models.User).filter(models.User.email == e).first() is not None:
        raise ValueError("That email is already registered.")
    user = models.User(
        username=u,
        email=e,
        password_hash=hash_password(password),
        full_name=(full_name or "").strip() or None,
        display_name=(full_name or u).strip()[:80],
        is_active=True,
        status=access.PENDING,
        is_onboarded=False,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    logger.info("Registered user: id=%s username=%s", user.id, user.username)
    return user


def authenticate(db: Session, identifier: str, password: str) -> Optional[models.User]:
    """Return the user if ``identifier`` + password check out, else None.
    ``identifier`` may be a username or an email — both are indexed."""
    user = get_by_username_or_email(db, identifier)
    if user is None or not user.is_active:
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def public_user(user: models.User) -> dict:
    """Safe-to-return shape — never leaks password_hash."""
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "full_name": user.full_name,
        "display_name": user.display_name,
        "is_onboarded": bool(user.is_onboarded),
        "zerodha_user_id": user.zerodha_user_id,
        "zerodha_user_name": user.zerodha_user_name,
        "status": access.status(user),
        "is_admin": access.is_admin(user),
        "sections": access.sections(user),
    }
