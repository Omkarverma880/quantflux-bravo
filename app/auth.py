"""
Session-cookie helpers for quantflux-bravo.

Multi-user as of the multi-user cutover: the session cookie stores the
authenticated user's DB id. Backed by Starlette's ``SessionMiddleware``,
signed with ``SECRET_KEY``.

Every active session is stamped with the process's ``APP_BOOT_TS`` (the
Unix time at which this Python process imported ``app.auth``). On any
restart / redeploy, ``APP_BOOT_TS`` changes, so cookies minted before the
restart no longer match and are treated as logged-out. This mirrors the
operator's QuantFlux expectation ("re-login after every deploy") without
needing a server-side session store or a ``SECRET_KEY`` rotation that
would break the Fernet-encrypted Kite secret alongside it.

The old single-operator ``OPERATOR_USER_ID`` constant is kept here for
backward compatibility — some boot-time helpers still use it as a
"pick the first user" fallback when no browser session is available.
It is NOT a trust boundary.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app import access
from app.db import get_db, models

SEEN_EVERY = timedelta(minutes=5)

# Fallback user id used only by boot-time broker reconnect, when there
# is no browser session to key off. Do not use for authorization.
LEGACY_OPERATOR_USER_ID = 1
OPERATOR_USER_ID = LEGACY_OPERATOR_USER_ID  # back-compat alias

# Captured once at import time. Stays constant for the life of this
# process; changes on every restart / redeploy.
APP_BOOT_TS = int(time.time())


def login_session(request: Request, user_id: int) -> None:
    request.session["user_id"] = int(user_id)
    request.session["boot_ts"] = APP_BOOT_TS


def logout_session(request: Request) -> None:
    request.session.pop("user_id", None)
    request.session.pop("boot_ts", None)
    # Also drop any legacy admin flag from the PIN-era settings gate.
    request.session.pop("admin_unlocked", None)


def current_user_id(request: Request) -> Optional[int]:
    """Return the signed-in user id, or ``None`` if the session has no
    user OR the cookie was minted by a previous process incarnation (which
    is treated as logged-out and silently cleared so the next request
    doesn't keep re-checking the same stale fields)."""
    uid = request.session.get("user_id")
    boot = request.session.get("boot_ts")
    if not uid or boot != APP_BOOT_TS:
        if uid or boot is not None:
            logout_session(request)
        return None
    return int(uid)


def current_user(request: Request, db: Session) -> Optional[models.User]:
    """The signed-in user, read fresh each time so that blocking works on the next click."""
    uid = current_user_id(request)
    user = db.query(models.User).filter(models.User.id == uid).first() if uid else None
    if user is None or not user.is_active or access.status(user) == access.BLOCKED:
        logout_session(request)
        return None
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if user.last_seen_at is None or now - user.last_seen_at > SEEN_EVERY:
        user.last_seen_at = now
        db.commit()
    return user


def signed_in(request: Request, db: Session = Depends(get_db)) -> models.User:
    user = current_user(request, db)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in")
    return user


def require_user(user: models.User = Depends(signed_in)) -> int:
    """FastAPI dep. Use with ``user_id: int = Depends(require_user)``.
    Returns the id of a signed-in, approved user."""
    if access.status(user) != access.APPROVED:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is waiting for approval.")
    return user.id


def needs(section: str):
    """Router dep: only users who were given this section."""
    assert section in access.SECTIONS

    def check(user: models.User = Depends(signed_in)) -> None:
        if section not in access.sections(user):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have access to this.")
    return check


def require_admin(user: models.User = Depends(signed_in)) -> models.User:
    if not access.is_admin(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin only.")
    return user


# Legacy alias — older routes imported this name. Keep it working so the
# refactor doesn't ripple to every caller at once.
require_login = require_user
