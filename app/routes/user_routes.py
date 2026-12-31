"""
Multi-user account endpoints.

* POST /api/user/register  — create account, sign the new user in.
* POST /api/user/login     — username/email + password → session cookie.
* POST /api/user/logout    — drop the session cookie.
* GET  /api/user/me        — current user (if signed in), approved or not.
* POST /api/user/password  — change your own password.

The session cookie is Starlette's ``SessionMiddleware``, already mounted
with a 14-hour max-age. We do NOT issue a JWT — this is a browser app;
cookies are simpler and already in place.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import access, auth, user_auth
from app.db import get_db, models
from app.engines.runner import ensure_settings

router = APIRouter()
logger = logging.getLogger("api.user")


class RegisterBody(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=6, max_length=200)
    full_name: str = Field("", max_length=100)


class LoginBody(BaseModel):
    # ``identifier`` may be a username OR an email
    identifier: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=200)


@router.post("/register")
def register(body: RegisterBody, request: Request, db: Session = Depends(get_db)):
    try:
        user = user_auth.create_user(
            db,
            username=body.username,
            email=body.email,
            password=body.password,
            full_name=body.full_name,
        )
    except ValueError as exc:
        # Known validation / uniqueness errors — return 400 with the reason.
        raise HTTPException(status_code=400, detail=str(exc))
    ensure_settings(db, user.id)
    auth.login_session(request, user.id)
    return {"ok": True, "user": user_auth.public_user(user)}


@router.post("/login")
def login(body: LoginBody, request: Request, db: Session = Depends(get_db)):
    user = user_auth.authenticate(db, body.identifier, body.password)
    if user is None:
        # Deliberately vague so the response never tells an attacker which
        # half was wrong.
        return JSONResponse({"error": "Wrong username or password."}, status_code=401)
    if access.status(user) == access.BLOCKED:
        return JSONResponse({"error": "Your access has been turned off."}, status_code=403)
    auth.login_session(request, user.id)
    return {"ok": True, "user": user_auth.public_user(user)}


@router.post("/logout")
def logout(request: Request):
    auth.logout_session(request)
    return {"ok": True}


@router.get("/me")
def me(request: Request, db: Session = Depends(get_db)):
    user = auth.current_user(request, db)
    if user is None:
        return {"signed_in": False, "user": None}
    return {"signed_in": True, "user": user_auth.public_user(user)}


class PasswordBody(BaseModel):
    current: str = Field(..., max_length=200)
    new: str = Field(..., min_length=8, max_length=200)


@router.post("/password")
def change_password(body: PasswordBody, user: models.User = Depends(auth.signed_in), db: Session = Depends(get_db)):
    if not user_auth.verify_password(body.current, user.password_hash):
        raise HTTPException(status_code=400, detail="Your current password is wrong.")
    user.password_hash = user_auth.hash_password(body.new)
    db.commit()
    return {"ok": True}
