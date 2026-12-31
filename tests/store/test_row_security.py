"""Prove database isolation even when a caller omits all application filters."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine


@pytest.fixture
async def rows(db_session):
    ids = []
    for _ in range(2):
        params = {"id": uuid4(), "doc": uuid4(), "chunk": uuid4()}
        for statement in (
            "INSERT INTO principals VALUES (:id,gen_random_uuid(),gen_random_uuid()::text,true)",
            "INSERT INTO documents(id,owner_id,principal_id,source,status) VALUES (:doc,'legacy',:id,'sample','ready')",
            "INSERT INTO chunks(id,document_id,chunk_index,content,embedding) VALUES (:chunk,:doc,0,'private',array_fill(1.0::real,ARRAY[1536])::vector)",
        ):
            await db_session.execute(text(statement), params)
        ids.append(params)
    await db_session.commit()
    return ids


@pytest.fixture
async def runtime(runtime_url):
    engine = create_async_engine(runtime_url, pool_size=1, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.mark.parametrize("rollback", [False, True])
async def test_pool_never_carries_identity(rows, runtime, rollback):
    async with runtime.connect() as conn:
        pid = await conn.scalar(text("SELECT pg_backend_pid()"))
        await conn.execute(
            text("SELECT set_config('rag.principal',:id,true)"),
            {"id": str(rows[0]["id"])},
        )
        for table in ("documents", "chunks"):
            assert (await conn.scalars(text(f"SELECT id FROM {table}"))).all() == [
                rows[0]["doc" if table == "documents" else "chunk"]
            ]
        if rollback:
            await conn.rollback()
        else:
            await conn.commit()
    async with runtime.connect() as conn:
        assert await conn.scalar(text("SELECT pg_backend_pid()")) == pid
        for table in ("documents", "chunks"):
            assert await conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO documents(id,owner_id,principal_id,source,status) VALUES(gen_random_uuid(),'principal/' || CAST(:id AS uuid)::text,:id,'fake','ready')",
        "INSERT INTO chunks(id,document_id,chunk_index,content,embedding) VALUES(gen_random_uuid(),:doc,1,'extra',array_fill(1.0::real,ARRAY[1536])::vector)",
    ],
)
async def test_foreign_writes_denied(rows, runtime, statement):
    async with runtime.connect() as conn:
        await conn.execute(
            text("SELECT set_config('rag.principal',:id,true)"),
            {"id": str(rows[0]["id"])},
        )
        with pytest.raises(DBAPIError, match="row-level security"):
            await conn.execute(text(statement), rows[1])
