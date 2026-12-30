"""
Shared base for every engine in this app.

An engine is a small, self-contained state machine that:
  1. Is ticked every N seconds by the background loop in server.py.
  2. Reads the current OI bias score from the upstream QuantFlux API.
  3. Decides whether to enter / hold / exit a position via `app.broker.BROKER`.
  4. Reports its state via `status()` for the UI.

Engines must NEVER:
  * import `kiteconnect` directly — go through `app.broker.BROKER`.
  * import `research.*` from QuantFlux — go through `app.quantflux_client`.
  * write to each other's state.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

logger = logging.getLogger("engines")


@dataclass
class EngineState:
    name: str
    is_active: bool = False
    last_tick_at: datetime | None = None
    last_tick_error: str | None = None
    open_positions: int = 0
    pnl_today: float = 0.0
    extras: dict[str, Any] = field(default_factory=dict)


class Engine:
    """Subclass and override ``_tick``. The public ``tick`` wraps error handling."""

    name = "base"
    # How often the background loop should call tick() for this engine.
    # Keep this generous — the upstream tape updates once a minute, so polling
    # faster costs network and buys nothing.
    tick_interval_s = 30

    def __init__(self) -> None:
        self.state = EngineState(name=self.name)

    def start(self) -> None:
        self.state.is_active = True
        logger.info("%s: started", self.name)

    def stop(self) -> None:
        self.state.is_active = False
        logger.info("%s: stopped", self.name)

    def tick(self) -> None:
        if not self.state.is_active:
            return
        try:
            self._tick()
            self.state.last_tick_at = datetime.utcnow()
            self.state.last_tick_error = None
        except Exception as exc:
            logger.exception("%s: tick failed", self.name)
            self.state.last_tick_error = f"{type(exc).__name__}: {exc}"

    def _tick(self) -> None:  # override in subclasses
        raise NotImplementedError

    def status(self) -> dict:
        return {
            "name": self.state.name,
            "is_active": self.state.is_active,
            "tick_interval_s": self.tick_interval_s,
            "last_tick_at": self.state.last_tick_at.isoformat() if self.state.last_tick_at else None,
            "last_tick_error": self.state.last_tick_error,
            "open_positions": self.state.open_positions,
            "pnl_today": self.state.pnl_today,
            "extras": self.state.extras,
        }
