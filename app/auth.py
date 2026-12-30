"""
Session-cookie helpers for quantflux-bravo.

Single-operator app: the cookie just records that the browser has completed
Zerodha OAuth for Account B. There is no username/password layer. Zerodha
itself is the identity provider; this cookie is only "yes, this browser
finished the OAuth dance".

Backed by Starlette's ``SessionMiddleware``, signed with ``SECRET_KEY``.
"""
from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, Request, status

# Keep this module decoupled from the DB — the DB's zerodha_session table
# is the source of truth for "is today's token valid". The cookie only
# says "this browser has authenticated at some point".
OPERATOR_USER_ID = 1


def login_session(request: Request) -> None:
    request.session["user_id"] = OPERATOR_USER_ID


def logout_session(request: Request) -> None:
    request.session.pop("user_id", None)


def current_user_id(request: Request) -> Optional[int]:
    uid = request.session.get("user_id")
    return int(uid) if uid else None


def require_login(request: Request) -> int:
    """FastAPI dep. Use with ``user_id: int = Depends(require_login)``."""
    uid = current_user_id(request)
    if not uid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="not signed in",
        )
    return uid
