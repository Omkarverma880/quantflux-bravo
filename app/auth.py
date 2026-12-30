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
from typing import Optional

from fastapi import HTTPException, Request, status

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
