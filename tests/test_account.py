"""Account data, order archive and Zerodha callback, against a fake Kite."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from kiteconnect import exceptions as kite_exc
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.middleware.sessions import SessionMiddleware

from app import account, auth, zerodha_auth
from app.broker import BROKER
from app.db import get_db, models
from app.db.base import Base
from app.routes import account_routes, admin_routes, auth_routes, engines_routes


class FakeKite:
    """Has only read methods, so any attempt to trade raises AttributeError."""

    def margins(self, segment):
        return {"net": 300.0, "available": {"live_balance": 203036.0}, "utilised": {"debits": 92577.0}}

    def positions(self):
        return {"net": [
            # Partly closed: 500 already realised, 50 still open.
            {"tradingsymbol": "NIFTYCE", "exchange": "NFO", "product": "MIS", "quantity": 50,
             "average_price": 100.0, "last_price": 110.0, "pnl": 1000.0, "multiplier": 1},
            {"tradingsymbol": "NIFTYPE", "exchange": "NFO", "product": "MIS", "quantity": 0,
             "average_price": 0, "last_price": 80.0, "pnl": -300.0, "multiplier": 1},
        ]}

    def ltp(self, instruments):
        return {"NFO:NIFTYCE": {"last_price": 112.0}}

    def orders(self):
        return [order("1", "BUY", 100), order("2", "SELL", 120)]


def order(oid, side, price, status="COMPLETE", when=None):
    return {"order_id": oid, "tradingsymbol": "NIFTYCE", "exchange": "NFO", "transaction_type": side,
            "quantity": 50, "average_price": price, "status": status, "order_timestamp": when or datetime.now()}


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add_all([models.User(id=1, username="one"), models.User(id=2, username="two")])
    session.commit()
    yield session
    session.close()


@pytest.fixture
def client(db):
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test")
    app.include_router(account_routes.router, prefix="/account")
    app.include_router(admin_routes.router, prefix="/admin")
    app.include_router(auth_routes.router, prefix="/auth")
    app.include_router(engines_routes.router, prefix="/engines")
    app.dependency_overrides[get_db] = lambda: db

    @app.post("/test-login/{uid}")
    def test_login(uid: int, request: Request):
        auth.login_session(request, uid)

    return TestClient(app)


@pytest.fixture
def kite(monkeypatch):
    fake = FakeKite()
    monkeypatch.setattr(zerodha_auth, "kite_for_user", lambda db, uid: fake)
    return fake


def test_summary_marks_open_positions_to_market_and_keeps_realised(db, kite):
    s = account.summary(db, 1)
    assert s["account"]["available"] == 203036.0
    assert s["account"]["used"] == 92577.0
    assert s["positions_count"] == 1
    assert s["total_pnl"] == 1000 + 2 * 50 - 300
    assert s["orders_today"] == 2


def test_failed_section_is_none_not_zero(db, kite, monkeypatch):
    def boom():
        raise RuntimeError("kite down")
    monkeypatch.setattr(kite, "positions", boom)
    s = account.summary(db, 1)
    assert s["total_pnl"] is None and s["positions"] is None
    assert s["warnings"] and s["account"] is not None


def test_expired_token_is_reported(db, kite, monkeypatch):
    def expired(_):
        raise kite_exc.TokenException("expired")
    monkeypatch.setattr(kite, "margins", expired)
    s = account.summary(db, 1)
    assert s["session_expired"] and not s["connected"]


def test_orders_upsert_and_stay_with_their_user(db):
    account.persist_orders(db, 1, [order("1", "BUY", 0, status="OPEN")])
    account.persist_orders(db, 1, [order("1", "BUY", 101)])
    account.persist_orders(db, 2, [order("1", "SELL", 55)])
    [day] = account.history(db, 1)
    assert [(o["status"], o["average_price"]) for o in day["orders"]] == [("COMPLETE", 101)]


def test_stale_open_orders_expire_and_days_are_newest_first(db):
    account.persist_orders(db, 1, [
        order("1", "BUY", 0, status="OPEN", when=datetime.now() - timedelta(days=1)), order("2", "BUY", 10)])
    days = account.history(db, 1)
    assert [d["date"] for d in days] == [date.today().isoformat(), (date.today() - timedelta(days=1)).isoformat()]
    assert days[1]["orders"][0]["status"] == "EXPIRED"


def test_account_and_engine_routes_need_sign_in(client):
    assert client.get("/account/summary").status_code == 401
    assert client.get("/account/history").status_code == 401
    assert client.post("/engines/auto_trade/start").status_code == 401


def test_blank_api_key_does_not_erase_saved_key(client, db):
    client.post("/test-login/1")
    client.put("/admin/kite-credentials", json={"api_key": "KEY123", "api_secret": "s1"})
    client.put("/admin/kite-credentials", json={"api_key": "", "api_secret": "s2"})
    assert zerodha_auth._resolve_creds(db, 1) == ("KEY123", "s2")


def test_callback_uses_cookie_user_and_connects_with_saved_key(client, db, monkeypatch):
    seen = {}
    monkeypatch.setattr(zerodha_auth, "complete_login",
                        lambda db, uid, token: seen.update(uid=uid) or {"access_token": "tok", "zerodha_user_name": "<b>x</b>"})
    monkeypatch.setattr(BROKER, "connect", lambda token, api_key: seen.update(token=token, api_key=api_key))
    url = "/auth/callback?status=success&request_token=r&user_id=2&redirect_params=user_id%3D2"
    assert client.get(url).status_code == 400
    client.post("/test-login/1")
    client.put("/admin/kite-credentials", json={"api_key": "KEY123", "api_secret": "s"})
    page = client.get(url)
    assert page.status_code == 200 and "<b>x</b>" not in page.text
    assert seen == {"uid": 1, "token": "tok", "api_key": "KEY123"}
