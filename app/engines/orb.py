"""
Opening-Range Breakout engine — STUB.

Future port of QuantFlux's ``research.gap_score_orb``. Waits for the 09:19
score, picks a direction, waits for the 5-min OR break, holds to 15:15.

Reference: ``../quantflux/research/gap_score_orb/engine.py``.
"""
from __future__ import annotations

from app.engines.base import Engine


class ORBEngine(Engine):
    name = "orb"
    tick_interval_s = 20

    def _tick(self) -> None:
        # TODO: port from ../quantflux/research/gap_score_orb/engine.py
        pass


ENGINE = ORBEngine()
