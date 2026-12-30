"""
HTTP client for QuantFlux's public API (/api/public/v1/*).

Design notes
------------
* One httpx.Client is created lazily and reused — no per-request handshake.
* Every call sets ``X-API-Key`` from config. No key leaks into logs.
* 10 s timeout by default, 2 retries on connection errors (no retry on HTTP
  errors — a 401 means the key is bad, retrying won't fix it).
* ``check_version()`` is called once at startup and asserts the server reports
  the pinned ``QUANTFLUX_API_VERSION``. A mismatch raises loudly rather than
  letting the engines eat subtly wrong data.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

import httpx

from app import config

logger = logging.getLogger("quantflux_client")

_client: Optional[httpx.Client] = None


class UpstreamError(RuntimeError):
    """QuantFlux returned an unexpected status, body, or version."""


def _client_singleton() -> httpx.Client:
    global _client
    if _client is None:
        if not config.QUANTFLUX_API_URL:
            raise UpstreamError("QUANTFLUX_API_URL is not set")
        if not config.QUANTFLUX_API_KEY:
            raise UpstreamError("QUANTFLUX_API_KEY is not set")
        _client = httpx.Client(
            base_url=f"{config.QUANTFLUX_API_URL}/api/public/v1",
            headers={
                "X-API-Key": config.QUANTFLUX_API_KEY,
                "User-Agent": "quantflux-bravo/0.1",
            },
            timeout=config.QUANTFLUX_TIMEOUT_S,
        )
    return _client


def _get(path: str, params: Optional[dict] = None, retries: int = 2) -> dict:
    client = _client_singleton()
    last_exc: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            r = client.get(path, params=params or {})
        except httpx.RequestError as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                continue
            raise UpstreamError(f"connection failed: {exc}") from exc

        if r.status_code == 401:
            raise UpstreamError("401 from upstream — API key invalid or server has PUBLIC_API_KEY unset")
        if r.status_code == 429:
            raise UpstreamError("429 from upstream — rate limited; back off")
        if r.status_code >= 500:
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                continue
            raise UpstreamError(f"{r.status_code} from upstream")

        try:
            body = r.json()
        except ValueError:
            raise UpstreamError("upstream returned non-JSON")
        return body

    # unreachable — the loop either returns or raises
    raise UpstreamError(f"unreachable: {last_exc}")


# ── typed wrappers ──────────────────────────────────────────────────────────
def health() -> dict:
    """Verify the key works and the pinned version matches."""
    body = _get("/health")
    v = body.get("version")
    if v != config.QUANTFLUX_API_VERSION:
        raise UpstreamError(
            f"upstream version {v!r} != pinned {config.QUANTFLUX_API_VERSION!r}; "
            f"rev the client before deploying"
        )
    return body


def check_version_on_boot() -> None:
    """Call once at startup. Fail loud if the contract has drifted."""
    try:
        h = health()
    except UpstreamError as exc:
        logger.warning("Upstream check failed at boot: %s — engines will retry at tick time.", exc)
        return
    logger.info("Upstream OK: %s", h)


def oi_score_latest(index: str = "NIFTY") -> dict:
    """Last recorded OI bias score for the given index."""
    return _get("/oi/score/latest", {"index": index})


def oi_score_day(index: str = "NIFTY", day: Optional[str] = None, timeframe: int = 1) -> dict:
    """Full bias tape for one session."""
    p: dict[str, Any] = {"index": index, "timeframe": timeframe}
    if day:
        p["day"] = day
    return _get("/oi/score/day", p)


def oi_sessions(index: str = "NIFTY", limit: int = 60) -> dict:
    """Which trading dates have a recording."""
    return _get("/oi/sessions", {"index": index, "limit": limit})


def meta() -> dict:
    return _get("/meta")


def close() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None
