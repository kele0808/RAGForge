"""Shared SQLAlchemy registry for application tables."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Alembic reads schema metadata from this registry."""
