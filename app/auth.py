"""
Session-cookie helpers for quantflux-bravo.

Multi-user as of the multi-user cutover: the session cookie stores the
authenticated user's DB id. Backed by Starlette's ``SessionMiddleware``,
signed with ``SECRET_KEY``.

The old single-operator ``OPERATOR_USER_ID`` constant is kept here for
backward compatibility — some boot-time helpers still use it as a
"pick the first user" fallback when no browser session is available.
It is NOT a trust boundary.
"""
from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, Request, status

# Fallback user id used only by boot-time broker reconnect, when there
# is no browser session to key off. Do not use for authorization.
LEGACY_OPERATOR_USER_ID = 1
OPERATOR_USER_ID = LEGACY_OPERATOR_USER_ID  # back-compat alias


def login_session(request: Request, user_id: int) -> None:
    request.session["user_id"] = int(user_id)


def logout_session(request: Request) -> None:
    request.session.pop("user_id", None)
    # Also drop any legacy admin flag from the PIN-era settings gate.
    request.session.pop("admin_unlocked", None)


def current_user_id(request: Request) -> Optional[int]:
    uid = request.session.get("user_id")
    return int(uid) if uid else None


def require_user(request: Request) -> int:
    """FastAPI dep. Use with ``user_id: int = Depends(require_user)``.
    Returns the signed-in user's DB id, or 401."""
    uid = current_user_id(request)
    if not uid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="not signed in",
        )
    return uid


# Legacy alias — older routes imported this name. Keep it working so the
# refactor doesn't ripple to every caller at once.
require_login = require_user
