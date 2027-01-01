"""Audit must fail when row security would hide part of the population."""

import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from rag.store.publication_inventory import inventory


async def test_restricted_report_fails_closed(reviewed_url):
    engine = create_async_engine(reviewed_url)
    try:
        with pytest.raises(DBAPIError) as failure:
            await inventory(engine)
        assert failure.value.orig.sqlstate == "42501"
    finally:
        await engine.dispose()


async def test_report_counts_each_document_once(db_session):
    from sqlalchemy import text

    await db_session.execute(
        text("""
        INSERT INTO documents(id,owner_id,source,status,deleted_at)
        VALUES (gen_random_uuid(),'private','private','ready',NULL),
               (gen_random_uuid(),'private','private','pending',NULL),
               (gen_random_uuid(),'private','private','failed',now())
    """)
    )
    await db_session.commit()
    assert await inventory(db_session.bind) == {
        "total": 3,
        "published": 0,
        "unreviewed": 1,
        "pending_or_failed": 1,
        "withdrawn": 1,
    }


@pytest.mark.parametrize("change", ["policy", "foreign_key"])
async def test_schema_drift_stops_startup(db_session, change):
    from sqlalchemy import text

    from rag.store.row_security import check_publication_schema

    connection = await db_session.connection()
    await check_publication_schema(connection)
    if change == "policy":
        await connection.execute(
            text("ALTER POLICY require_publication ON documents USING (true)")
        )
    else:
        await connection.execute(
            text("ALTER TABLE documents DROP CONSTRAINT fk_document_publication")
        )
        await connection.execute(
            text("""
            ALTER TABLE documents ADD CONSTRAINT fk_document_publication FOREIGN KEY(publication_job_id)
            REFERENCES ingestion_jobs(id) DEFERRABLE INITIALLY DEFERRED
        """)
        )
    with pytest.raises(RuntimeError, match="publication"):
        await check_publication_schema(connection)
    await db_session.rollback()
