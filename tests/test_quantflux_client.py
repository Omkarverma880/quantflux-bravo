"""
Smoke tests for app.quantflux_client — no network, uses respx to mock httpx.
"""
from __future__ import annotations

import os

os.environ.setdefault("QUANTFLUX_API_URL", "https://upstream.example.com")
os.environ.setdefault("QUANTFLUX_API_KEY", "test-key-12345")

import httpx
import pytest
import respx

from app import quantflux_client as api


@pytest.fixture(autouse=True)
def _reset_client():
    api.close()
    yield
    api.close()


def test_health_ok():
    with respx.mock(base_url="https://upstream.example.com/api/public/v1") as mock:
        mock.get("/health").mock(
            return_value=httpx.Response(200, json={"status": "ok", "version": "1.0.0", "server_time": 1.0})
        )
        out = api.health()
        assert out["version"] == "1.0.0"


def test_health_version_mismatch():
    with respx.mock(base_url="https://upstream.example.com/api/public/v1") as mock:
        mock.get("/health").mock(
            return_value=httpx.Response(200, json={"status": "ok", "version": "2.0.0"})
        )
        with pytest.raises(api.UpstreamError, match="version"):
            api.health()


def test_oi_score_latest_passes_index():
    with respx.mock(base_url="https://upstream.example.com/api/public/v1") as mock:
        route = mock.get("/oi/score/latest", params={"index": "SENSEX"}).mock(
            return_value=httpx.Response(200, json={"status": "ok", "score": 12.3})
        )
        out = api.oi_score_latest("SENSEX")
        assert route.called
        assert out["score"] == 12.3


def test_401_raises_loud():
    with respx.mock(base_url="https://upstream.example.com/api/public/v1") as mock:
        mock.get("/oi/score/latest").mock(
            return_value=httpx.Response(401, json={"detail": "invalid api key"})
        )
        with pytest.raises(api.UpstreamError, match="401"):
            api.oi_score_latest()


def test_sends_api_key_header():
    with respx.mock(base_url="https://upstream.example.com/api/public/v1") as mock:
        route = mock.get("/health").mock(
            return_value=httpx.Response(200, json={"status": "ok", "version": "1.0.0"})
        )
        api.health()
        assert route.called
        sent = route.calls[0].request
        assert sent.headers["x-api-key"] == "test-key-12345"
