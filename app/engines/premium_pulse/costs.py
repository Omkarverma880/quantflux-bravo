"""Zerodha's option charges (rates from zerodha.com/charges, December 2026). An estimate:
the contract note is the truth."""
from __future__ import annotations

BROKERAGE = 20.0                # per executed order
STT_SELL = 0.0015
TRANSACTION = {"NFO": 0.0003553, "BFO": 0.000325}
SEBI = 10 / 1e7
STAMP_BUY = 0.00003
GST = 0.18


def charges(exchange: str, buy_value: float, sell_value: float, orders: int) -> float:
    turnover = buy_value + sell_value
    brokerage = BROKERAGE * orders
    transaction = turnover * TRANSACTION[exchange]
    sebi = turnover * SEBI
    return round(brokerage + transaction + sebi + GST * (brokerage + transaction + sebi)
                 + sell_value * STT_SELL + buy_value * STAMP_BUY, 2)
