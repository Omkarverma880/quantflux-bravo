from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app import auth, config, outbound_ip, quantflux_client as api

router = APIRouter()


@router.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "service": "quantflux-bravo",
        "config": config.summary(),
    }


@router.get("/outbound-ip")
def get_outbound_ip() -> dict:
    """The address to whitelist in Zerodha. No sign-in, so it can be opened right after a deploy."""
    found = outbound_ip.lookup()
    if found is None:
        raise HTTPException(503, "Could not find the outbound IP right now. Try again in a minute.")
    return found


@router.get("/upstream/health", dependencies=[Depends(auth.require_admin)])
def upstream_health() -> dict:
    """Did my key work against QuantFlux just now?"""
    try:
        return {"status": "ok", "upstream": api.health()}
    except api.UpstreamError as exc:
        return {"status": "error", "message": str(exc)}
