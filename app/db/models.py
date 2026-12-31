"""
ORM models for quantflux-bravo. The Scalper and ORB tables live with their engines.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON, BigInteger, Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer,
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
    # Access, decided by the admin (app/access.py). No status means pending.
    status = Column(String(10))
    access = Column(JSONB)
    last_seen_at = Column(DateTime)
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


class StrategyConfig(Base):
    """Each engine's settings for each user."""
    __tablename__ = "strategy_configs"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    strategy_name = Column(String(100), nullable=False)
    config = Column(JSONB, nullable=False, default=dict)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (UniqueConstraint("user_id", "strategy_name"),)


class OIBiasTick(Base):
    """One minute of QuantFlux's score, copied from its public API."""
    __tablename__ = "oi_bias_tick"

    id = Column(Integer, primary_key=True)
    index_key = Column(String(16), nullable=False)
    trading_date = Column(Date, nullable=False)
    minute = Column(Integer, nullable=False)  # minutes from midnight, IST
    score = Column(Float)
    label = Column(String(24))
    spot = Column(Float)
    spot_change_pct = Column(Float)
    pcr_oi = Column(Float)
    max_pain = Column(Float)
    straddle = Column(Float)
    atm_iv = Column(Float)
    expiry = Column(Date)
    dte = Column(Integer)

    __table_args__ = (UniqueConstraint("index_key", "trading_date", "minute", name="uq_oi_bias_tick_slot"),)


class OIAutoPosition(Base):
    """One automatic option position opened from the OI Lab bias score.

    Positions are held across days (BTST until the target fills or the contract expires), so
    every piece of state lives here rather than in memory: a restart, a reconnect or a crash
    re-reads this table and carries on exactly where it stopped.

    ``(user_id, index_key, side, signal_date)`` is unique. That is the rule "one call and one
    put per index per day" enforced by the database itself, so no amount of loop re-entry or
    duplicate ticks can open a second position for the same side on the same day. A failed or
    rejected attempt reuses the same row and counts in ``entry_attempts``.

    ``mode`` is frozen at entry. Switching the desk from paper to live does not turn earlier
    paper positions into live ones — they keep being managed as paper until they close.

    ``events`` is an append-only audit trail: every order id, every GTT id, every status the
    broker reported and every decision taken, with the time it happened.
    """
    __tablename__ = "oi_auto_position"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False)
    index_key = Column(String(16), nullable=False)          # NIFTY | SENSEX
    side = Column(String(2), nullable=False)                # CE | PE
    signal_date = Column(Date, nullable=False)
    mode = Column(String(8), nullable=False, default="paper")
    # PENDING_ENTRY → OPEN → (EXIT_PENDING) → CLOSED, or FAILED if no fill ever happened
    state = Column(String(20), nullable=False, default="PENDING_ENTRY")

    signal_minute = Column(Integer)
    signal_score = Column(Float)
    signal_spot = Column(Float)

    tradingsymbol = Column(String(40))
    exchange = Column(String(8))
    instrument_token = Column(BigInteger)
    strike = Column(Float)
    expiry = Column(Date)
    lot_size = Column(Integer)
    lots = Column(Integer)
    qty = Column(Integer)

    entry_tag = Column(String(20))                          # Kite order tag, for recovery
    entry_order_id = Column(String(40))
    entry_attempts = Column(Integer, default=0)
    entry_placed_at = Column(DateTime)
    entry_price = Column(Float)                             # average FILL price, never LTP
    entry_time = Column(DateTime)

    target_multiple = Column(Float)
    target_price = Column(Float)
    stop_price = Column(Float)                              # None = no stop loss
    # the target / stop rule in force when the position was opened, so a later settings
    # change never moves the exits of a position that is already open
    exit_spec = Column(JSONB)
    gtt_id = Column(String(40))
    gtt_status = Column(String(20))

    exit_order_id = Column(String(40))
    exit_placed_at = Column(DateTime)
    exit_price = Column(Float)
    exit_time = Column(DateTime)
    exit_reason = Column(String(24))                        # TARGET | STOP | EXPIRY | MANUAL | EXTERNAL | EXPIRED

    realised_pnl = Column(Float)
    ltp = Column(Float)
    ltp_at = Column(DateTime)
    peak_price = Column(Float)                              # highest premium seen since entry

    needs_attention = Column(Boolean, default=False)
    attention = Column(Text)
    events = Column(JSONB, default=list)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "index_key", "side", "signal_date",
                         name="uq_oi_auto_one_side_per_day"),
        Index("idx_oi_auto_user_state", "user_id", "state"),
    )
