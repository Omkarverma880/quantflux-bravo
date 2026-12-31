"""
Premium Pulse tables. Every time is naive IST, like the other engines.

The unique constraints are what stops duplicates, also when two copies of the app overlap
during a deploy: one selection and one trade per user, index, side and day, one order per
tag, one GTT per trade and sequence number.
"""
from __future__ import annotations

from sqlalchemy import (
    BigInteger, Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)

from app.db.base import Base
from app.db.models import JSONB

ACTIVE = ("ENTRY_PENDING", "OPEN", "EXITING")


class PulseSelection(Base):
    """The contract locked at 09:20 for one side, or why there is none."""
    __tablename__ = "premium_pulse_selection"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    index_key = Column(String(16), nullable=False)
    side = Column(String(2), nullable=False)
    trade_date = Column(Date, nullable=False)
    status = Column(String(10), nullable=False)             # LOCKED | SKIPPED
    reason = Column(Text)
    tradingsymbol = Column(String(40))
    exchange = Column(String(8))
    instrument_token = Column(BigInteger)
    strike = Column(Float)
    expiry = Column(Date)
    lot_size = Column(Integer)
    reference_premium = Column(Float)
    trigger_price = Column(Float)
    selected_at = Column(DateTime)
    signal_price = Column(Float)                            # first premium seen at or above the trigger
    signal_at = Column(DateTime)

    __table_args__ = (UniqueConstraint("user_id", "index_key", "side", "trade_date", name="uq_pulse_selection"),)


class PulseTrade(Base):
    """ENTRY_PENDING -> OPEN -> EXITING -> CLOSED, or FAILED when nothing was ever bought."""
    __tablename__ = "premium_pulse_trade"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    index_key = Column(String(16), nullable=False)
    side = Column(String(2), nullable=False)
    trade_date = Column(Date, nullable=False)
    mode = Column(String(8), nullable=False)                # fixed at entry
    state = Column(String(16), nullable=False)
    version = Column(Integer, nullable=False)

    tradingsymbol = Column(String(40), nullable=False)
    exchange = Column(String(8), nullable=False)
    instrument_token = Column(BigInteger, nullable=False)
    strike = Column(Float)
    expiry = Column(Date, nullable=False)
    lot_size = Column(Integer, nullable=False)
    lots = Column(Integer, nullable=False)
    qty = Column(Integer, nullable=False)                   # ordered, then actually bought
    reference_premium = Column(Float)
    trigger_price = Column(Float)

    entry_attempts = Column(Integer, nullable=False, default=0)
    fail_kind = Column(String(12))                          # REFUSED | UNFILLED | LOST
    entry_price = Column(Float)                             # average fill
    entry_time = Column(DateTime)

    # the rules in force at entry; later setting changes never move an open position
    stop_pct = Column(Float, nullable=False)
    target_pct = Column(Float)                              # None: target off
    exit_mode = Column(String(10), nullable=False)
    stop_price = Column(Float)
    target_price = Column(Float)
    exit_due = Column(DateTime)

    gtt_failures = Column(Integer, nullable=False, default=0)
    gtt_retry_at = Column(DateTime)

    exit_reason = Column(String(16))
    exit_price = Column(Float)
    exit_time = Column(DateTime)
    gross_pnl = Column(Float)
    charges = Column(Float)
    net_pnl = Column(Float)

    ltp = Column(Float)
    ltp_at = Column(DateTime)
    attention = Column(Text)
    created_at = Column(DateTime)

    __table_args__ = (
        UniqueConstraint("user_id", "index_key", "side", "trade_date", name="uq_pulse_trade"),
        Index("ix_pulse_trade_state", "user_id", "state"),
    )
    __mapper_args__ = {"version_id_col": version}


class PulseOrder(Base):
    """One order. The row is committed before the order is sent, so its tag can find it again."""
    __tablename__ = "premium_pulse_order"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    trade_id = Column(Integer, ForeignKey("premium_pulse_trade.id", ondelete="CASCADE"), nullable=False, index=True)
    purpose = Column(String(6), nullable=False)             # ENTRY | EXIT | GTT (sent by Zerodha when a GTT fired)
    tag = Column(String(20), nullable=False)
    order_id = Column(String(40))
    qty = Column(Integer, nullable=False)
    filled = Column(Integer, nullable=False, default=0)
    limit_price = Column(Float)
    avg_price = Column(Float)
    status = Column(String(20), nullable=False)
    message = Column(Text)
    placed_at = Column(DateTime, nullable=False)
    cancel_at = Column(DateTime)

    __table_args__ = (UniqueConstraint("user_id", "tag", name="uq_pulse_order_tag"),)


class PulseGtt(Base):
    __tablename__ = "premium_pulse_gtt"

    id = Column(Integer, primary_key=True)
    trade_id = Column(Integer, ForeignKey("premium_pulse_trade.id", ondelete="CASCADE"), nullable=False)
    seq = Column(Integer, nullable=False)
    gtt_id = Column(String(40))
    kind = Column(String(6), nullable=False)                # single | oco
    stop_price = Column(Float, nullable=False)
    target_price = Column(Float)
    qty = Column(Integer, nullable=False)
    status = Column(String(12), nullable=False)             # PLACING | ACTIVE | TRIGGERED | CANCELLED | FAILED | GONE | SIMULATED
    message = Column(Text)
    placed_at = Column(DateTime, nullable=False)
    ended_at = Column(DateTime)

    __table_args__ = (UniqueConstraint("trade_id", "seq", name="uq_pulse_gtt"),)


class PulseLog(Base):
    """Audit trail. Never holds credentials: only what the engine passes in."""
    __tablename__ = "premium_pulse_log"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    trade_id = Column(Integer, index=True)
    at = Column(DateTime, nullable=False)
    level = Column(String(8), nullable=False)               # info | alert
    event = Column(String(32), nullable=False)
    detail = Column(JSONB)

    __table_args__ = (Index("ix_pulse_log_user", "user_id", "id"),)
