"""
Thin proxy over the upstream score API, so the UI and engines use the
same local URL and the upstream key never leaves the server process.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException

from app import quantflux_client as api

router = APIRouter()


@router.get("/latest")
def latest(index: str = "NIFTY") -> dict:
    try:
        return api.oi_score_latest(index)
    except api.UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/day")
def day(index: str = "NIFTY", day: Optional[str] = None, timeframe: int = 1) -> dict:
    try:
        return api.oi_score_day(index, day, timeframe)
    except api.UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/sessions")
def sessions(index: str = "NIFTY", limit: int = 60) -> dict:
    try:
        return api.oi_sessions(index, limit)
    except api.UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
