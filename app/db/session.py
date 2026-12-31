"""
Database engine, session factory, FastAPI dep, and ``init_db`` for startup.

Design notes
------------
* Pattern mirrors ``../quantflux/core/database.py`` deliberately — the two
  apps evolve in parallel and keeping the shape identical makes it obvious
  when something drifts.
* Postgres on Railway (primary), SQLite for local dev (fallback). Pool knobs
  only apply to Postgres; SQLite needs ``check_same_thread=False`` because
  FastAPI's threadpool shares the connection across request threads.
* ``init_db()`` imports the models module to register every class on
  ``Base.metadata`` BEFORE calling ``create_all``. If you add a new model,
  it is registered automatically as long as it lives in ``app.db.models``.
"""
from __future__ import annotations

import logging
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app import config
from app.db.base import Base

logger = logging.getLogger("db")

_POOL = int(os.getenv("DB_POOL_SIZE", "5"))
_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", "5"))

_is_sqlite = config.DATABASE_URL.startswith("sqlite")

_engine_kwargs: dict = {"pool_pre_ping": True, "echo": False}
if _is_sqlite:
    # SQLite's default pool is StaticPool when used from a file URL; the
    # check_same_thread flag is the one that actually matters for FastAPI.
    _engine_kwargs["connect_args"] = {"check_same_thread": False}
else:
    _engine_kwargs.update(pool_size=_POOL, max_overflow=_OVERFLOW, pool_recycle=1800)

engine = create_engine(config.DATABASE_URL, **_engine_kwargs)

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


def get_db():
    """FastAPI dependency. Usage: ``db: Session = Depends(get_db)``."""
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_db_session() -> Session:
    """Non-generator for background tasks. Caller must close it."""
    return SessionLocal()


def init_db() -> None:
    """Idempotent — create any table that does not already exist, and run
    small inline column migrations for tables that existed before.

    Must be called inside the FastAPI lifespan, after config is loaded.
    Safe to re-run: ``create_all`` only creates missing tables, and the
    column shim uses ``IF NOT EXISTS`` semantics.
    """
    # Importing the module side-effects every model class onto Base.metadata.
    # Keep the import local so test suites that stub out the DB can skip it.
    from app.db import models  # noqa: F401
    from app.engines.gap_score_orb import models as _orb  # noqa: F401
    from app.engines.premium_pulse import models as _pulse  # noqa: F401
    from app.engines.scalper import models as _scalper  # noqa: F401
    Base.metadata.create_all(bind=engine)
    _ensure_users_columns()


def _ensure_users_columns() -> None:
    """Add multi-user columns to an existing ``users`` table if they are
    missing. On a brand-new DB this is a no-op because ``create_all``
    already added them. On an existing bravo Postgres (shipped before
    multi-user) this performs the one-time migration without Alembic.
    """
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    if "users" not in insp.get_table_names():
        return
    existing = {c["name"] for c in insp.get_columns("users")}
    # Keep every added column nullable so ALTER TABLE never blocks on
    # existing rows. API-level validation enforces presence on register.
    new_cols = {
        "username": "VARCHAR(50)",
        "email": "VARCHAR(255)",
        "password_hash": "VARCHAR(255)",
        "full_name": "VARCHAR(100)",
        "is_onboarded": "BOOLEAN DEFAULT FALSE",
        "status": "VARCHAR(10)",
        "access": "JSON" if _is_sqlite else "JSONB",
        "last_seen_at": "TIMESTAMP",
    }
    missing = {k: v for k, v in new_cols.items() if k not in existing}
    if not missing:
        return
    with engine.begin() as conn:
        for name, type_ in missing.items():
            conn.execute(text(f"ALTER TABLE users ADD COLUMN {name} {type_}"))
    logger.info("Added columns to users: %s", list(missing))
