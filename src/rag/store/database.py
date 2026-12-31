"""Build database pools with the isolation required for evidence rechecks."""

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


def create_runtime_engine(database_url: str) -> AsyncEngine:
    """The application lifespan owns this engine and disposes it on shutdown."""
    return create_async_engine(
        database_url,
        pool_pre_ping=True,
        hide_parameters=True,
        isolation_level="READ COMMITTED",
    )
