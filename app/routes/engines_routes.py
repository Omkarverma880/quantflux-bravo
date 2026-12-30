"""
Start / stop / status for each engine.

Minimal control surface — all heavy decisions live inside the engines
themselves. This router just flips is_active and reports status.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app import auth, engines
from app.broker import BROKER

router = APIRouter(dependencies=[Depends(auth.require_user)])

_BY_NAME = {e.name: e for e in engines.ALL_ENGINES}


@router.get("/status")
def status_all() -> dict:
    return {
        "broker_connected": BROKER.is_connected(),
        "engines": [e.status() for e in engines.ALL_ENGINES],
    }


@router.get("/{name}/status")
def status_one(name: str) -> dict:
    eng = _BY_NAME.get(name)
    if eng is None:
        raise HTTPException(status_code=404, detail=f"unknown engine {name!r}")
    return eng.status()


@router.post("/{name}/start")
def start(name: str) -> dict:
    eng = _BY_NAME.get(name)
    if eng is None:
        raise HTTPException(status_code=404, detail=f"unknown engine {name!r}")
    eng.start()
    return eng.status()


@router.post("/{name}/stop")
def stop(name: str) -> dict:
    eng = _BY_NAME.get(name)
    if eng is None:
        raise HTTPException(status_code=404, detail=f"unknown engine {name!r}")
    eng.stop()
    return eng.status()
