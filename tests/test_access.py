"""Approval, per-section access and the admin, against the real app."""
from __future__ import annotations

import re
from datetime import date

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import access, config, user_auth
from app import quantflux_client as api
from app.db import get_db, models
from app.engines import runner
from app.server import app

PW = "secret123"
PUBLIC = {"/api/health", "/api/outbound-ip", "/api/user/register", "/api/user/login", "/api/user/logout", "/api/user/me",
          "/api/auth/status", "/api/auth/logout", "/api/admin/status", "/api/admin/unlock", "/api/admin/lock"}
SCORE = "/api/score/latest"
KEYS = "/api/admin/kite-credentials"
DESK = "/api/index-strategy/oi-lab/autotrade/desk"


@pytest.fixture
def site(db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_USERNAME", "boss")
    monkeypatch.setattr(api, "oi_score_latest", lambda index: {"score": 1})
    app.dependency_overrides[get_db] = lambda: db
    user_auth.create_user(db, "carol", "carol@x.com", PW)
    db.add(models.User(username="boss", email="boss@x.com", password_hash=user_auth.hash_password(PW)))
    db.commit()
    yield db
    app.dependency_overrides.clear()


def sign_in(name, password=PW):
    http = TestClient(app)
    r = http.post("/api/user/login", json={"identifier": name, "password": password})
    http.login = r
    return http


def carol(db):
    return db.query(models.User).filter_by(username="carol").one()


def allow(db, status, *sections):
    return sign_in("boss").put(f"/api/admin/users/{carol(db).id}", json={"status": status, "sections": list(sections)})


def api_calls():
    out = []

    def walk(routes, prefix=""):
        for r in routes:
            if isinstance(r, APIRoute):
                path = prefix + r.path
                if path.startswith("/api/") and path not in PUBLIC:
                    out.extend((m, path.replace("{index}", "NIFTY")) for m in r.methods)
            elif getattr(r, "original_router", None) is not None:
                walk(r.original_router.routes, prefix + r.include_context.prefix)
    walk(app.routes)
    return [(m, re.sub(r"\{[^}]+\}", "1", p)) for m, p in out]


def test_every_api_refuses_strangers_and_pending_users(site):
    calls = api_calls()
    assert len(calls) > 40 and ("GET", SCORE) in calls and ("GET", DESK) in calls
    stranger, pending = TestClient(app), sign_in("carol")
    for method, path in calls:
        assert stranger.request(method, path, json={}, follow_redirects=False).status_code in (400, 401), (method, path)
        if path != "/api/user/password":
            assert pending.request(method, path, json={}, follow_redirects=False).status_code in (400, 403), (method, path)


def test_new_account_waits_then_sees_only_what_it_was_given(site):
    http = TestClient(app)
    r = http.post("/api/user/register", json={"username": "dave", "email": "dave@x.com", "password": PW})
    assert r.status_code == 200
    me = http.get("/api/user/me").json()["user"]
    assert (me["status"], me["sections"], me["is_admin"]) == ("pending", [], False)
    assert http.get(SCORE).status_code == 403

    http = sign_in("carol")
    assert allow(site, "approved", "score").json()["sections"] == ["score"]
    assert http.get(SCORE).status_code == 200
    assert [http.get(p).status_code for p in (KEYS, DESK, "/api/account/summary", "/api/admin/users")] == [403] * 4
    assert allow(site, "approved", "trading").json()["sections"] == ["score", "trading"]
    assert [http.get(p).status_code for p in (KEYS, DESK, SCORE)] == [200] * 3


def test_block_works_on_the_next_click(site):
    allow(site, "approved", "score")
    http = sign_in("carol")
    assert http.get(SCORE).status_code == 200
    allow(site, "blocked")
    assert http.get(SCORE).status_code == 401 and http.get("/api/user/me").json()["signed_in"] is False
    again = sign_in("carol").login
    assert again.status_code == 403 and "turned off" in again.json()["error"]
    assert sign_in("carol", "wrong-password").login.status_code == 401


def test_only_the_named_user_is_admin(site, monkeypatch):
    allow(site, "approved", "score", "trading")
    boss = site.query(models.User).filter_by(username="boss").one()
    assert sign_in("carol").put(f"/api/admin/users/{carol(site).id}", json={"status": "approved"}).status_code == 403
    http = sign_in("boss")
    assert http.get("/api/user/me").json()["user"]["is_admin"] is True
    assert http.put(f"/api/admin/users/{boss.id}", json={"status": "blocked"}).status_code == 409
    assert http.put(f"/api/admin/users/{carol(site).id}", json={"status": "approved", "sections": ["admin"]}).status_code == 422
    listed = http.get("/api/admin/users")
    assert "password" not in listed.text and "kite" not in listed.text
    monkeypatch.setattr(config, "ADMIN_USERNAME", "")
    assert http.get("/api/admin/users").status_code == 403


def test_admin_name_cannot_be_claimed(site, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_USERNAME", "bosss")       # misspelled on Railway
    http = TestClient(app)
    for name, email in (("Bosss", "z@x.com"), ("me@x.com", "z@x.com")):
        assert http.post("/api/user/register", json={"username": name, "email": email, "password": PW}).status_code == 400
    monkeypatch.setattr(config, "ADMIN_USERNAME", "owner@x.com")
    assert http.post("/api/user/register", json={"username": "zed", "email": "Owner@x.com", "password": PW}).status_code == 400


def test_losing_trading_stops_entries_but_not_open_positions(site, monkeypatch):
    allow(site, "approved", "trading")
    uid = carol(site).id
    S, day = models.StrategyConfig, date.today()
    site.query(S).filter(S.user_id == uid).delete()
    site.add_all([S(user_id=uid, strategy_name=n, config=c) for n, c in
                  (("oi_autotrade", {"running": True, "x": 1}), ("scalper", {"running": True}),
                   ("gap_score_orb", {"running": True}), ("premium_pulse", {"entries_stopped": False}))])
    site.add(models.ZerodhaSession(user_id=uid, access_token="t", login_date=day))
    site.commit()
    ran = []
    monkeypatch.setattr(runner, "get_db_session", lambda: site)
    monkeypatch.setattr(site, "close", lambda: None)
    monkeypatch.setattr(runner, "get_user_broker", lambda db, u: "broker")
    run = lambda: (ran.clear(), runner._each_connected_user(lambda db, u, b: ran.append(u)), ran == [uid])[2]
    assert run()
    allow(site, "approved", "score")
    cfg = {r.strategy_name: r.config for r in site.query(S).filter(S.user_id == uid)}
    assert cfg == {"oi_autotrade": {"running": False, "x": 1}, "scalper": {"running": False},
                   "gap_score_orb": {"running": False}, "premium_pulse": {"entries_stopped": True}}
    assert not run()
    P = models.OIAutoPosition
    site.add(P(user_id=uid, mode="live", state="OPEN", signal_date=day, index_key="NIFTY", side="CE"))
    site.commit()
    assert access.open_positions(site, uid) == {"live": 1, "paper": 0} and run()
    allow(site, "blocked")
    assert run()


def test_boot_pauses_unapproved_engines_only_when_there_is_an_admin(site, monkeypatch):
    S = models.StrategyConfig
    site.query(S).delete()
    site.add(S(user_id=carol(site).id, strategy_name="scalper", config={"running": True}))
    site.commit()
    running = lambda: site.query(S).one().config["running"]
    monkeypatch.setattr(config, "ADMIN_USERNAME", "typo")
    access.check_on_boot(site)
    assert running() is True
    monkeypatch.setattr(config, "ADMIN_USERNAME", "boss")
    access.check_on_boot(site)
    assert running() is False


def test_change_password(site):
    http = sign_in("carol")
    url = "/api/user/password"
    assert http.post(url, json={"current": "nope", "new": "brandnew99"}).status_code == 400
    assert http.post(url, json={"current": PW, "new": "short"}).status_code == 422
    assert http.post(url, json={"current": PW, "new": "brandnew99"}).status_code == 200
    assert sign_in("carol").login.status_code == 401 and sign_in("carol", "brandnew99").login.status_code == 200
