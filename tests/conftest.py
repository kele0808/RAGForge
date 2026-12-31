from __future__ import annotations

import os
from pathlib import Path

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytest_plugins = ["support.document_fixtures"]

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


@pytest.fixture(scope="session")
def runtime_url(_migrated_test_db):
    """Exercise the actual API privileges on a disposable local login."""
    import secrets

    import psycopg
    from psycopg import sql

    name = "rag_test_api_" + secrets.token_hex(8)
    password = secrets.token_hex(24)
    role = sql.Identifier(name)
    with psycopg.connect(_TEST_DB_URL.replace("+asyncpg", ""), autocommit=True) as conn:
        conn.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                role, sql.Literal(password)
            )
        )
        try:
            conn.execute(
                sql.SQL(
                    "GRANT SELECT, INSERT ON public.documents, public.chunks TO {}"
                ).format(role)
            )
            conn.execute(
                sql.SQL(
                    "GRANT SELECT ON public.principals, public.legacy_bindings TO {}"
                ).format(role)
            )
            conn.execute(
                sql.SQL(
                    "GRANT EXECUTE ON FUNCTION public.department_documents(uuid), public.lock_active_principal(uuid), public.rag_actor(), public.upload_withdrawn(text[]), public.withdraw_document(uuid) TO {}"
                ).format(role)
            )
            yield _TEST_DB_URL.replace("rag:rag@", f"{name}:{password}@")
        finally:
            # This generated role owns no application objects. Release its grants.
            conn.execute(sql.SQL("DROP OWNED BY {}").format(role))
            conn.execute(sql.SQL("DROP ROLE {}").format(role))
