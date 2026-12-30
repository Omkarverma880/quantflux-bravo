"""
ORM models for quantflux-bravo.

Phase C.1 ships the minimum needed for Account B to run with persistence:

* ``users``                — one row per human operator (single-operator for v1).
* ``zerodha_session``      — Account B access token + login date, per user.
* ``watchlist_symbol``     — which equities are eligible for Auto Trade, with
                             per-symbol paper/live opt-in flags.
* ``auto_trade_position``  — one row per Auto Trade position; survives a
                             restart (Phase C.3 wires the engine to it).
* ``auto_trade_event``     — append-only audit trail per position.

Reference patterns (read-only, do not import):
  ``../quantflux/core/models.py`` (User, ZerodhaSession)
  ``../quantflux/research/equity_autotrade/models.py``
      (EquityAutoPosition, EquityAutoEvent, EquityAutoSymbolPref)
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON, Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer,
    String, Text, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB as _PG_JSONB

from app.db.base import Base

# Use JSONB on Postgres (indexable, binary-packed) and fall back to generic
# JSON on SQLite for local dev. The import of JSONB always succeeds; the
# dialect-level fallback is what actually matters at CREATE TABLE time.
JSONB = JSON().with_variant(_PG_JSONB(), "postgresql")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    """One row per human operator. Multi-user as of Phase C.2+.

    Columns added in the multi-user cutover are **nullable** in the
    schema so that the migration shim can ALTER TABLE on an existing
    deployment without failing. The API layer enforces presence at
    register time.

    ``zerodha_user_id`` / ``zerodha_user_name`` are populated by Kite
    after a successful OAuth — they identify Account B (or whichever
    Zerodha account this user wires up), not this app.
    """
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    # App-level account (new in multi-user phase)
    username = Column(String(50), unique=True, index=True)
    email = Column(String(255), unique=True, index=True)
    password_hash = Column(String(255))
    full_name = Column(String(100))
    is_onboarded = Column(Boolean, nullable=False, default=False)
    # Kept for display before Zerodha name is known
    display_name = Column(String(80), nullable=False, default="operator")
    # Populated by Kite after OAuth
    zerodha_user_id = Column(String(32))
    zerodha_user_name = Column(String(120))
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class UserSettings(Base):
    """Per-user editable settings. Single-operator for v1 — one row keyed
    by ``user_id``. Holds the Kite API key (plain) and API secret
    (Fernet-encrypted) so the operator can rotate credentials from the UI
    without a Railway redeploy. Both nullable until the operator sets
    them via ``/settings``.
    """
    __tablename__ = "user_settings"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     unique=True, nullable=False, index=True)
    kite_api_key = Column(String(80))
    # Fernet ciphertext of the Kite API secret — never log, never return
    # over the wire. ``app.encryption`` handles encrypt/decrypt.
    kite_api_secret_enc = Column(Text)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class ZerodhaSession(Base):
    """One row per (user, login_date). Access tokens expire daily on Kite,
    so this table naturally grows one row per day the user signs in.

    ``access_token`` is sensitive — Phase C.2 may wrap it in a Fernet layer
    before writing (mirroring QuantFlux's ``core/auth.py``). Until then
    treat column reads/writes as secret-equivalent: never log the value.
    """
    __tablename__ = "zerodha_session"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    access_token = Column(Text, nullable=False)
    login_date = Column(Date, nullable=False)
    created_at = Column(DateTime, nullable=False, default=_utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "login_date", name="uq_zs_user_date"),
    )


class WatchlistSymbol(Base):
    """A symbol Auto Trade (and later engines) may act on. Both opt-in
    flags default off; the user turns them on explicitly in the dashboard.
    """
    __tablename__ = "watchlist_symbol"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    symbol = Column(String(32), nullable=False)
    exchange = Column(String(8), nullable=False, default="NSE")
    display_name = Column(String(120))
    enabled = Column(Boolean, nullable=False, default=True)
    paper_enabled = Column(Boolean, nullable=False, default=False)
    live_enabled = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "symbol", "exchange", name="uq_wl_user_sym"),
    )


class OrderHistory(Base):
    """Every Zerodha order seen for a user. Kite forgets orders overnight, so
    this table is the only source for lifetime analytics."""
    __tablename__ = "order_history"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    order_id = Column(String(50), nullable=False)
    order_date = Column(Date, nullable=False)
    order_time = Column(DateTime)  # IST, as Kite reports it
    tradingsymbol = Column(String(100), nullable=False)
    exchange = Column(String(10))
    transaction_type = Column(String(10), nullable=False)
    quantity = Column(Integer, nullable=False)
    filled_quantity = Column(Integer, nullable=False, default=0)
    price = Column(Float)
    average_price = Column(Float)
    status = Column(String(40))
    tag = Column(String(50))
    order_type = Column(String(20))
    product = Column(String(10))

    __table_args__ = (
        UniqueConstraint("user_id", "order_id", name="uq_oh_user_order"),
        Index("ix_oh_user_date", "user_id", "order_date"),
    )


class AutoTradePosition(Base):
    """One Auto Trade position. Lifecycle: PENDING → OPEN → CLOSED (or FAILED).

    Field set mirrors ``EquityAutoPosition`` in the reference so Phase C.3
    can port the engine state-machine with zero shape-translation.
    """
    __tablename__ = "auto_trade_position"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    exchange = Column(String(8), nullable=False, default="NSE")
    side = Column(String(4), nullable=False, default="BUY")

    mode = Column(String(6), nullable=False, default="paper")      # paper | live
    state = Column(String(12), nullable=False, default="PENDING")  # PENDING|OPEN|CLOSED|FAILED

    signal_date = Column(Date, nullable=False)
    signal_minute = Column(Integer, nullable=False)
    signal_score = Column(Float)
    signal_label = Column(String(20))

    entry_price = Column(Float)
    entry_qty = Column(Integer)
    entry_capital = Column(Float)
    entry_at = Column(DateTime)
    entry_order_id = Column(String(48))
    entry_tag = Column(String(32))

    target_price = Column(Float)
    stop_price = Column(Float)

    exit_price = Column(Float)
    exit_at = Column(DateTime)
    exit_reason = Column(String(20))          # TARGET|STOP|SCORE|EOD|MANUAL|FAILED
    exit_order_id = Column(String(48))
    exit_tag = Column(String(32))

    pnl_gross = Column(Float)
    pnl_charges = Column(Float, default=0.0)
    pnl_net = Column(Float)
    pnl_pct = Column(Float)

    note = Column(String(300))
    config_snapshot = Column(JSONB, default=dict)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        Index("ix_atp_user_date_state", "user_id", "signal_date", "state"),
        Index("ix_atp_user_symbol_date", "user_id", "symbol", "signal_date"),
    )


class AutoTradeEvent(Base):
    """Append-only per-position log. One row per state transition
    (OPENED_PAPER, OPENED_LIVE, ENTRY_FAILED, CLOSED, …).
    """
    __tablename__ = "auto_trade_event"

    id = Column(Integer, primary_key=True, index=True)
    position_id = Column(Integer,
                         ForeignKey("auto_trade_position.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    at = Column(DateTime, nullable=False, default=_utcnow)
    what = Column(String(24), nullable=False)
    detail = Column(JSONB, default=dict)
