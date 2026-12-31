"""
Exchange trading days for NSE and BSE derivatives, which share one holiday list.

2027 is copied from NSE circular NSE/FAOP/78112 (22 Dec 2026). Add each new year when the
exchange publishes it, or set MARKET_HOLIDAYS_EXTRA (comma-separated ISO dates) for a
closure announced at short notice. An unlisted closure is still safe: quotes do not move,
so nothing is selected or bought, and a due exit waits for the next session.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from app import config
from app.engines import indices as IX

HOLIDAYS = {date.fromisoformat(d) for d in (
    "2026-12-25",
    "2027-01-26", "2027-03-10", "2027-03-22", "2027-03-26", "2027-04-14", "2027-04-15",
    "2027-04-19", "2027-05-17", "2027-06-16", "2027-10-29",
)} | config.MARKET_HOLIDAYS_EXTRA


def is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in HOLIDAYS


def next_trading_day(day: date) -> date:
    day += timedelta(days=1)
    while not is_trading_day(day):
        day += timedelta(days=1)
    return day


def market_open(now: datetime) -> bool:
    minute = now.hour * 60 + now.minute
    return is_trading_day(now.date()) and IX.SESSION_OPEN_MIN <= minute < IX.SESSION_CLOSE_MIN


def warning(today: date) -> str | None:
    for year in {today.year, next_trading_day(today).year}:
        if not any(h.year == year for h in HOLIDAYS):
            return f"No exchange holiday list for {year}. Only weekends are treated as closed."
    return None
