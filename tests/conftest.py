from __future__ import annotations

import os
from pathlib import Path

import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from alembic import command

pytest_plugins = ["document_fixtures"]

_TEST_DB_URL = "postgresql+asyncpg://rag:rag@localhost:5432/ragforge_test"
os.environ["DATABASE_URL"] = _TEST_DB_URL
REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def _migrated_test_db():
    """Apply migrations once before the first database test."""
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", _TEST_DB_URL.replace("+asyncpg", "+psycopg"))
    command.upgrade(cfg, "head")


@pytest_asyncio.fixture
async def db_session(_migrated_test_db):
    """每一个test 一个独立session；测试完 TRUNCATE 保持干净"""
    engine = create_async_engine(_TEST_DB_URL)
    Session = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with Session() as session:
            yield session
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("TRUNCATE documents, chunks, principals, departments CASCADE")
            )
        await engine.dispose()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--runslow", action="store_true", help="Run real model tests")


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    if config.getoption("--runslow"):
        return
    skip = pytest.mark.skip(reason="requires --runslow (model download)")
    for item in items:
        if item.get_closest_marker("slow"):
            item.add_marker(skip)


@pytest.fixture
def mock_model_permissions(monkeypatch):
    """Opt in only suites exercising simulated business model calls."""
    from rag.config import settings

    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(
        settings,
        "model_egress_allowed",
        frozenset(
            {
                "document_embedding",
                "query_embedding",
                "history_rewrite",
                "answer_generation",
            }
        ),
    )
