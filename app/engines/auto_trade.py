"""
Auto Trade engine — STUB.

Future port of QuantFlux's ``research.equity_autotrade``. Reads the current
OI bias score from upstream and enters a direction trade on Account B when
the score crosses a threshold.

Do not implement here without reading the reference engine first:
``../quantflux/research/equity_autotrade/engine.py``.
"""
from __future__ import annotations

from app import quantflux_client as api
from app.engines.base import Engine


class AutoTradeEngine(Engine):
    name = "auto_trade"
    tick_interval_s = 30

    def _tick(self) -> None:
        snap = api.oi_score_latest("NIFTY")
        self.state.extras["last_score"] = snap.get("score")
        self.state.extras["last_label"] = snap.get("label")
        self.state.extras["is_live"] = snap.get("is_live", False)
        # TODO: port the real decision logic from
        # ../quantflux/research/equity_autotrade/engine.py


ENGINE = AutoTradeEngine()
