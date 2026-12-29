"""Exercise transaction locks with independent database connections."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from rag.config import settings
from rag.ingest.pipeline import IngestPipeline
from rag.models.document import Document
from rag.store.repository import Repository
from rag.store.uploads import UploadConflict, UploadMismatch


async def upload(session, embedder, *, owner="alice", raw=b"policy", name="a.md"):
    return await IngestPipeline(Repository(session), embedder).ingest_upload(
        raw, source=name, owner_id=owner, key="request-1"
    )


def fake_embedder():
    embedder = AsyncMock()
    embedder.embed_text.return_value = [[1.0] * settings.embedding_dim]
    return embedder


async def test_user_scoped_replay_and_tombstone(db_session):
    embedder = fake_embedder()
    first = await upload(db_session, embedder)
    assert first.chunk_count == 1
    assert await upload(db_session, embedder) == first
    for change in [{"raw": b"other"}, {"name": "b.md"}]:
        with pytest.raises(UploadMismatch):
            await upload(db_session, embedder, **change)
    assert embedder.embed_text.await_count == 1
    other = await upload(db_session, embedder, owner="bob")
    assert other.document_id != first.document_id
    repo = Repository(db_session)
    assert not await repo.soft_delete(first.document_id, owner_id="bob")
    assert await repo.soft_delete(first.document_id, owner_id="alice")
    assert not await repo.soft_delete(first.document_id, owner_id="alice")
    with pytest.raises(UploadConflict):
        await upload(db_session, embedder)
    assert embedder.embed_text.await_count == 2


async def test_concurrent_retries_skip_embedding(db_session):
    started, release = asyncio.Event(), asyncio.Event()
    embedder = fake_embedder()

    async def pause(texts):
        started.set()
        await release.wait()
        return [[1.0] * settings.embedding_dim]

    embedder.embed_text.side_effect = pause
    async with asyncio.timeout(4):
        async with AsyncSession(db_session.bind) as other:
            task = asyncio.create_task(upload(other, embedder))
            try:
                await started.wait()
                with pytest.raises(UploadConflict):
                    await upload(db_session, embedder)
            finally:
                release.set()
                first = await task
    assert await upload(db_session, embedder) == first
    assert embedder.embed_text.await_count == 1
    assert await db_session.scalar(select(func.count()).select_from(Document)) == 1


@pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError])
async def test_failed_upload_can_retry(db_session, error):
    embedder = fake_embedder()
    embedder.embed_text.side_effect = error
    with pytest.raises(error):
        await upload(db_session, embedder)
    assert not db_session.in_transaction()
    assert (await upload(db_session, fake_embedder())).chunk_count == 1
