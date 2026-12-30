"""What the copied engines expect from the app around them."""
from __future__ import annotations

import logging


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def is_trading_blocked(user_id: int) -> tuple[bool, str | None]:
    """Bravo has no risk fence, by the user's choice."""
    return False, None


def notify_strategy_order(strategy: str, message: str) -> None:
    logging.getLogger("engines.orders").info("%s: %s", strategy, message.replace("\n", " | "))
