"""
Scalper engine — STUB.

Future port of QuantFlux's ``research.scalper``. Short-horizon intraday on
Account B driven by the OI bias tape.

Reference: ``../quantflux/research/scalper/engine.py``.
"""
from __future__ import annotations

from app.engines.base import Engine


class ScalperEngine(Engine):
    name = "scalper"
    tick_interval_s = 10

    def _tick(self) -> None:
        # TODO: port from ../quantflux/research/scalper/engine.py
        pass


ENGINE = ScalperEngine()
