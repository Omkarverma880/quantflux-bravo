"""app.config reads the environment once, at import, so set it before any test module loads."""
import os

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["QUANTFLUX_API_URL"] = "https://upstream.example.com"
os.environ["QUANTFLUX_API_KEY"] = "test-key-12345"

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, models
from app.engines.gap_score_orb import models as _orb  # noqa: F401
from app.engines.premium_pulse import models as _pulse  # noqa: F401
from app.engines.scalper import models as _scalper  # noqa: F401


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add_all([models.User(id=1, username="one"), models.User(id=2, username="two")])
    session.commit()
    yield session
    session.close()
