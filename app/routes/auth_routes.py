"""
Zerodha OAuth endpoints — per user.

Flow (now that bravo is multi-user):
  1. Browser must be app-signed-in (session cookie set by /api/user/login).
  2. ``GET /api/auth/login`` → 302 to Kite consent, with the user's id
     encoded in ``redirect_params``.
  3. Kite redirects back to ``/api/auth/callback?request_token=...
     &redirect_params=user_id=X`` (Kite forwards our param back verbatim).
  4. Callback resolves user_id (from the param, or the session as a
     fallback), exchanges the token, upserts ``zerodha_session``,
     reconnects BROKER (singleton — last writer wins for now).
  5. ``/status`` and ``/logout`` are also per-user.
"""
from __future__ import annotations

import logging
from typing import Optional
from urllib.parse import parse_qs, unquote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import auth, zerodha_auth
from app.broker import BROKER
from app.db import get_db

router = APIRouter()
logger = logging.getLogger("api.auth")


@router.get("/login")
def login(request: Request, db: Session = Depends(get_db)):
    """302 → Kite consent screen. Requires an app session cookie: without
    it we don't know which user is signing in."""
    uid = auth.current_user_id(request)
    if not uid:
        return JSONResponse(
            {"error": "Not signed in. Register or log in first, then connect Zerodha."},
            status_code=401,
        )
    try:
        return RedirectResponse(zerodha_auth.login_url(db, uid), status_code=302)
    except RuntimeError as exc:
        # Config gap — e.g. no API key saved for this user yet.
        return JSONResponse({"error": str(exc)}, status_code=400)


def _resolve_callback_user(request: Request) -> Optional[int]:
    """Pick the user id for a callback request. Prefer the value Kite
    forwarded in ``redirect_params``; fall back to the app session cookie
    if that is missing."""
    qp = request.query_params
    direct = qp.get("user_id")
    if direct:
        try:
            return int(direct)
        except (TypeError, ValueError):
            pass
    raw = qp.get("redirect_params") or ""
    for candidate in (raw, unquote(raw)):
        if not candidate:
            continue
        try:
            parsed = parse_qs(candidate)
            if parsed.get("user_id"):
                return int(parsed["user_id"][0])
        except (TypeError, ValueError):
            continue
    # Last resort — the current session cookie.
    return auth.current_user_id(request)


@router.get("/callback")
def callback(request: Request, db: Session = Depends(get_db)):
    qp = request.query_params
    status_q = qp.get("status", "")
    request_token = qp.get("request_token", "")

    if status_q != "success" or not request_token:
        return HTMLResponse(_result_page(
            heading="Login failed",
            body="No request token received from Zerodha. Close this tab and try again.",
            ok=False,
        ), status_code=400)

    user_id = _resolve_callback_user(request)
    if not user_id:
        return HTMLResponse(_result_page(
            heading="Login error",
            body="Could not determine which account this callback is for. Please retry from the app.",
            ok=False,
        ), status_code=400)

    try:
        result = zerodha_auth.complete_login(db, user_id, request_token)
    except Exception as exc:
        logger.exception("callback: complete_login failed for user_id=%s", user_id)
        return HTMLResponse(_result_page(
            heading="Login error",
            body=str(exc),
            ok=False,
        ), status_code=500)

    # Make sure the browser's session matches the user we just logged in.
    # (Covers the case where a user opens the Kite consent in one tab but
    # lands here with a different app session active.)
    auth.login_session(request, user_id)

    broker_ok = True
    broker_why = ""
    try:
        BROKER.connect(result["access_token"])
    except Exception as exc:
        broker_ok = False
        broker_why = str(exc)
        logger.warning("callback: broker.connect failed: %s", exc)

    name = result.get("zerodha_user_name") or result.get("zerodha_user_id") or "operator"
    body = f"Signed in as <b>{name}</b>. Redirecting to the dashboard…"
    if not broker_ok:
        body += f"<br><br><span style='color:#ff9; font-size:13px'>(broker auto-connect warning: {broker_why})</span>"
    return HTMLResponse(_result_page(heading="Welcome", body=body, ok=True))


@router.get("/status")
def status(request: Request, db: Session = Depends(get_db)):
    """Zerodha/broker status for the currently signed-in user."""
    uid = auth.current_user_id(request)
    if not uid:
        return {
            "cookie_set": False,
            "authenticated": False,
            "broker_connected": BROKER.is_connected(),
            "profile": None,
        }
    db_auth = zerodha_auth.is_authenticated(db, uid)
    return {
        "cookie_set": True,
        "authenticated": bool(db_auth),
        "broker_connected": BROKER.is_connected(),
        "profile": zerodha_auth.profile_summary(db, uid),
    }


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    uid = auth.current_user_id(request)
    if uid:
        try:
            zerodha_auth.logout(db, uid)
        except Exception as exc:
            logger.warning("zerodha logout: %s", exc)
    # Only disconnect the shared BROKER if nobody else has a token today.
    try:
        if not zerodha_auth.any_valid_today_token(db):
            BROKER.disconnect()
    except Exception as exc:
        logger.warning("broker disconnect: %s", exc)
    return {"status": "logged_out"}


# ── small HTML helper for the two interstitial responses ────────────────────
def _result_page(*, heading: str, body: str, ok: bool) -> str:
    accent = "#34e3a0" if ok else "#ff6470"
    # After a successful OAuth land the operator in the signed-in app view
    # (/dashboard), not the marketing landing (/).
    redirect_js = (
        "<script>setTimeout(function(){location.href='/dashboard'}, 1200)</script>"
        if ok else ""
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>quantflux-bravo</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  html,body{{height:100%;margin:0;background:#03050f;color:#f3f7ff;
    font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}}
  .wrap{{min-height:100vh;display:grid;place-items:center;padding:24px}}
  .card{{max-width:460px;padding:32px;border:1px solid rgba(140,165,220,.28);
    border-radius:18px;background:linear-gradient(180deg,rgba(8,14,34,.95),rgba(3,5,15,.95));
    text-align:center;box-shadow:0 20px 60px -20px rgba(0,0,0,.6),0 0 40px -20px {accent}66}}
  h2{{margin:0 0 10px;font-size:26px;letter-spacing:-.02em;color:{accent}}}
  p{{margin:0;color:#aab6d0}}
</style></head>
<body><div class="wrap"><div class="card">
  <h2>{heading}</h2>
  <p>{body}</p>
</div></div>
{redirect_js}
</body></html>
"""
