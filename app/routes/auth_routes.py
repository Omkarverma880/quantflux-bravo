"""
Zerodha OAuth endpoints, per user.

``/login`` sends the signed-in user to Kite; ``/callback`` exchanges the
request token and stores the session against the user in the signed cookie.
"""
from __future__ import annotations

import logging
from html import escape

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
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
        return HTMLResponse(_result_page(
            heading="Not signed in",
            body="Sign in to the app first, then connect Zerodha.", ok=False), status_code=401)
    try:
        return RedirectResponse(zerodha_auth.login_url(db, uid), status_code=302)
    except RuntimeError as exc:
        # Config gap — e.g. no API key saved for this user yet.
        return HTMLResponse(_result_page(heading="Setup needed", body=str(exc), ok=False), status_code=400)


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

    user_id = auth.current_user_id(request)
    if not user_id:
        return HTMLResponse(_result_page(
            heading="Login error",
            body="Your app session has ended. Sign in again, then reconnect Zerodha.",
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

    broker_ok = True
    broker_why = ""
    try:
        BROKER.connect(result["access_token"], zerodha_auth.api_key_for(db, user_id))
    except Exception as exc:
        broker_ok = False
        broker_why = str(exc)
        logger.warning("callback: broker.connect failed: %s", exc)

    name = result.get("zerodha_user_name") or result.get("zerodha_user_id") or "operator"
    body = f"Connected as {name}. Returning to your dashboard…"
    if not broker_ok:
        body += f" (Broker warning: {broker_why})"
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
    # Opened as a popup: tell the app tab and close. Opened directly (popup
    # blocked): the close is a no-op and the redirect takes over.
    redirect_js = (
        "<script>new BroadcastChannel('bravo').postMessage('zerodha_connected');"
        "window.close();"
        "setTimeout(function(){location.href='/dashboard'}, 900)</script>"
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
  <h2>{escape(heading)}</h2>
  <p>{escape(body)}</p>
</div></div>
{redirect_js}
</body></html>
"""
