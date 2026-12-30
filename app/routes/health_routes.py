from __future__ import annotations

from fastapi import APIRouter

from app import config, quantflux_client as api

router = APIRouter()


@router.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "service": "quantflux-bravo",
        "config": config.summary(),
    }


@router.get("/upstream/health")
def upstream_health() -> dict:
    """Did my key work against QuantFlux just now?"""
    try:
        return {"status": "ok", "upstream": api.health()}
    except api.UpstreamError as exc:
        return {"status": "error", "message": str(exc)}
