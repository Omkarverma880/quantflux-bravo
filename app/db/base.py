"""
Declarative base for every ORM model in quantflux-bravo.

Kept in its own tiny module so ``session.py`` and ``models.py`` can import it
without a circular dependency (session imports Base here; models imports Base
here; session also imports models to register them before create_all).
"""
from __future__ import annotations

from sqlalchemy.orm import declarative_base

Base = declarative_base()
