"""
Zerodha OAuth endpoints for Account B.

Flow
----
1. Browser hits ``GET /api/auth/login`` → 302 to Kite's consent screen.
2. User authenticates on Kite → Kite redirects to ``KITE_REDIRECT_URL``
   (must equal ``/api/auth/callback`` on this deployment).
3. Callback exchanges ``request_token`` for an access token, writes the
   ``zerodha_session`` row, sets the session cookie, connects ``BROKER``,
   and returns an interstitial that sends the browser back to ``/``.
4. ``/status`` tells the landing page whether to show "Sign in" or
   "Signed in as <name>".
5. ``POST /logout`` clears today's DB session + cookie + disconnects broker.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import auth, zerodha_auth
from app.broker import BROKER
from app.db import get_db

router = APIRouter()
logger = logging.getLogger("api.auth")


@router.get("/login")
def login(db: Session = Depends(get_db)):
    """302 → Kite consent screen. Does not set the session cookie — that
    happens in the callback once Kite confirms the user."""
    try:
        return RedirectResponse(zerodha_auth.login_url(db), status_code=302)
    except RuntimeError as exc:
        # Misconfig — show the reason inline so the user can fix it in
        # /settings (or Railway env vars as a fallback).
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.get("/callback")
def callback(request: Request, db: Session = Depends(get_db)):
    """Kite redirects here with ``?status=success&request_token=...``.

    Query params are read from ``request`` so we don't shadow Python builtins
    (``status``) and so unknown params (``redirect_params``, Kite extras)
    don't trip FastAPI's signature validation.
    """
    qp = request.query_params
    status_q = qp.get("status", "")
    request_token = qp.get("request_token", "")

    if status_q != "success" or not request_token:
        return HTMLResponse(_result_page(
            heading="Login failed",
            body="No request token received from Zerodha. Close this tab and try again.",
            ok=False,
        ), status_code=400)

    try:
        result = zerodha_auth.complete_login(db, request_token)
    except Exception as exc:
        logger.exception("callback: complete_login failed")
        return HTMLResponse(_result_page(
            heading="Login error",
            body=str(exc),
            ok=False,
        ), status_code=500)

    auth.login_session(request)

    # Best-effort broker connect. If this fails, the token is still stored
    # (engines can connect on next tick / lifespan); surface a soft warning
    # on the interstitial rather than failing the whole login.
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
    """Lightweight probe used by the landing page to swap the Sign in label."""
    uid = auth.current_user_id(request)
    db_auth = zerodha_auth.is_authenticated(db)
    return {
        "cookie_set": uid is not None,
        "authenticated": bool(uid and db_auth),
        "broker_connected": BROKER.is_connected(),
        "profile": zerodha_auth.profile_summary(db),
    }


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    try:
        zerodha_auth.logout(db)
    except Exception as exc:
        logger.warning("logout: DB clear failed: %s", exc)
    auth.logout_session(request)
    try:
        BROKER.disconnect()
    except Exception as exc:
        logger.warning("logout: broker.disconnect failed: %s", exc)
    return {"status": "logged_out"}


# ── small HTML helper for the two interstitial responses ────────────────────
def _result_page(*, heading: str, body: str, ok: bool) -> str:
    """Minimal self-contained page served by the callback. Matches the
    landing page's dark palette and auto-redirects on success."""
    accent = "#34e3a0" if ok else "#ff6470"
    redirect_js = (
        "<script>setTimeout(function(){location.href='/'}, 1200)</script>"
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
