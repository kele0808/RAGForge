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
                text(
                    "TRUNCATE documents, chunks, principals, departments, policy_scopes CASCADE"
                )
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
    yield from _runtime_login(worker=False)


@pytest.fixture(scope="session")
def worker_url(_migrated_test_db):
    yield from _runtime_login(worker=True)


@pytest.fixture(scope="session")
def reviewed_url(_migrated_test_db):
    yield from _runtime_login(worker=False, reviewed=True)


@pytest.fixture(scope="session")
def publisher_url(_migrated_test_db):
    yield from _runtime_login(
        worker=False, execute="public.issue_policy(uuid,bigint,uuid,jsonb,text)"
    )


@pytest.fixture(scope="session")
def billing_url(_migrated_test_db):
    yield from _runtime_login(
        worker=False,
        execute="public.pending_ingestion_charges(text,uuid,integer), public.ingestion_charge_batches(text,uuid)",
    )


@pytest.fixture(scope="session")
def monitor_url(_migrated_test_db):
    yield from _runtime_login(worker=False, monitor=True)


def _runtime_login(
    *,
    worker: bool,
    reviewed: bool = False,
    execute: str | None = None,
    monitor: bool = False,
):
    """Exercise the actual runtime privileges on disposable logins."""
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
            if monitor:
                conn.execute(
                    sql.SQL(
                        "GRANT SELECT(id,bucket,evidence_only) ON public.ingestion_sources TO {}"
                    ).format(role)
                )
                conn.execute(
                    sql.SQL(
                        "GRANT SELECT(registration_id,state,created_at,batches,lease_until) ON public.ingestion_jobs TO {}"
                    ).format(role)
                )
                yield _TEST_DB_URL.replace("rag:rag@", f"{name}:{password}@")
                return
            if execute:
                conn.execute(
                    sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                        sql.SQL(execute), role
                    )
                )
                yield _TEST_DB_URL.replace("rag:rag@", f"{name}:{password}@")
                return
            conn.execute(
                sql.SQL(
                    "GRANT SELECT ON public.documents, public.chunks TO {}"
                    if reviewed
                    else "GRANT SELECT, INSERT ON public.documents, public.chunks TO {}"
                ).format(role)
            )
            conn.execute(
                sql.SQL(
                    "GRANT SELECT ON public.principals, public.legacy_bindings TO {}"
                ).format(role)
            )
            conn.execute(
                sql.SQL(
                    "GRANT EXECUTE ON FUNCTION public.department_documents(uuid), public.lock_active_principal(uuid), public.rag_actor() TO {}"
                ).format(role)
            )
            if worker:
                for grant in (
                    "GRANT SELECT(id,bucket,evidence_only) ON public.ingestion_sources TO {}",
                    "GRANT SELECT,UPDATE(state,attempt,lease_until,batches,document_id) ON public.ingestion_jobs TO {}",
                    "GRANT EXECUTE ON FUNCTION public.reviewed_source(uuid,uuid,text) TO {}",
                ):
                    conn.execute(sql.SQL(grant).format(role))
            else:
                conn.execute(
                    sql.SQL(
                        "GRANT EXECUTE ON FUNCTION public.upload_withdrawn(text[]), public.withdraw_document(uuid), public.ingestion_receipt(uuid,boolean), public.accept_ingestion(uuid,text,text),public.resolve_policy(uuid,date,bigint) TO {}"
                    ).format(role)
                )
            yield _TEST_DB_URL.replace("rag:rag@", f"{name}:{password}@")
        finally:
            # This generated role owns no application objects. Release its grants.
            conn.execute(sql.SQL("DROP OWNED BY {}").format(role))
            conn.execute(sql.SQL("DROP ROLE {}").format(role))


@pytest.fixture
async def register_source(db_session, monkeypatch):
    from hashlib import sha256
    from uuid import uuid4

    from rag.config import settings
    from rag.ingest.formats import Section
    from rag.ingest.review import review_digest

    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")

    async def register(actor, content="approved", *, evidence_only=False):
        registration = uuid4()
        await db_session.execute(
            text("""
          INSERT INTO ingestion_sources(id,principal_id,bucket,object_key,version_id,source,raw_digest,review_digest,evidence_only,expires_at)
          VALUES (:id,:actor,'approved-archive','private/file.md','v1','file.md',:raw,:review,:restricted,clock_timestamp()+interval '1 hour')
        """),
            {
                "id": registration,
                "actor": actor,
                "raw": sha256(content.encode()).hexdigest(),
                "restricted": evidence_only,
                "review": review_digest(
                    "file.md", content.encode(), [Section(content)]
                ),
            },
        )
        await db_session.commit()
        return registration

    return register
