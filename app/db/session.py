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
    """Idempotent — create any table that does not already exist.

    Must be called inside the FastAPI lifespan, after config is loaded.
    Safe to re-run: ``create_all`` only creates missing tables.
    """
    # Importing the module side-effects every model class onto Base.metadata.
    # Keep the import local so test suites that stub out the DB can skip it.
    from app.db import models  # noqa: F401
    Base.metadata.create_all(bind=engine)
