import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import outbound_ip
from app.server import app


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
    monkeypatch.setattr(outbound_ip, "_cached", None)


@respx.mock
def test_outbound_ip_needs_no_login_and_shows_every_address():
    replies = ("203.0.113.7", "203.0.113.9\n", "<html>oops</html>")
    routes = [respx.get(u).mock(return_value=httpx.Response(200, text=t)) for u, t in zip(outbound_ip.SERVICES, replies)]
    http = TestClient(app)
    r = http.get("/api/outbound-ip")
    assert r.status_code == 200
    assert (r.json()["outbound_ip"], r.json()["outbound_ips"]) == ("203.0.113.7", ["203.0.113.7", "203.0.113.9"])
    http.get("/api/outbound-ip")
    assert [x.call_count for x in routes] == [1, 1, 1]


@respx.mock
def test_a_failed_lookup_is_an_error_and_is_not_remembered():
    for u in outbound_ip.SERVICES:
        respx.get(u).mock(side_effect=httpx.ConnectError("down"))
    http = TestClient(app)
    assert http.get("/api/outbound-ip").status_code == 503
    respx.get(outbound_ip.SERVICES[0]).mock(return_value=httpx.Response(200, text="203.0.113.7"))
    assert http.get("/api/outbound-ip").status_code == 200
