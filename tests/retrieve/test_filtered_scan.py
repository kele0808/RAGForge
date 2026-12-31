"""Exercise the production SQL, including restoration within a caller transaction."""

import asyncio

import pytest
from sqlalchemy import text

from rag.config import settings
from rag.retrieve.vector import VectorSearcher
from rag.store.repository import NewChunk, Repository


class Encoder:
    async def embed_text(self, texts):
        return [[1.0] * 1536 for _ in texts]


@pytest.mark.parametrize("limit, expected", [(2, "exact"), (1, "iterative")])
@pytest.mark.parametrize("previous", ["off", "relaxed_order"])
async def test_authorized_cutover(db_session, monkeypatch, limit, expected, previous):
    monkeypatch.setattr(settings, "vector_scan_timeout_ms", 3000)
    monkeypatch.setattr(settings, "vector_exact_limit", limit)
    for owner, values in (("visible", [-1, 1, 0]), ("other", [1])):
        await Repository(db_session).create_document(
            source=owner,
            owner_id=owner,
            chunks=[
                NewChunk(content=str(i), chunk_index=i, embedding=[v] * 1536)
                for i, v in enumerate(values)
            ],
        )
    await db_session.scalar(
        text("SELECT set_config('hnsw.iterative_scan', :mode, true)"),
        {"mode": previous},
    )
    await db_session.execute(text("SET LOCAL hnsw.ef_search = 17"))
    await db_session.execute(text("SET LOCAL statement_timeout = 1500"))
    searcher = VectorSearcher(db_session, Encoder())
    hits = await searcher.search("secret", user_id="visible", top_k=3)
    assert [(h.source, h.content) for h in hits] == [("visible", "1"), ("visible", "0")]
    assert searcher.scan_paths == [expected]
    assert await db_session.scalar(text("SHOW hnsw.ef_search")) == "17"
    assert await db_session.scalar(text("SHOW statement_timeout")) == "1500ms"
    assert await db_session.scalar(text("SHOW hnsw.iterative_scan")) == previous


async def test_scan_deadline_is_shared(db_session, monkeypatch):
    from rag.retrieve.planning import Route

    monkeypatch.setattr(settings, "vector_scan_timeout_ms", 300)
    searcher = VectorSearcher(db_session, Encoder())

    async def slow(*args):
        assert (
            await db_session.scalar(text("SHOW hnsw.iterative_scan")) == "strict_order"
        )
        await asyncio.sleep(0.2)
        return []

    monkeypatch.setattr(searcher, "_nearest", slow)
    with pytest.raises(TimeoutError):
        await searcher.search_many((Route("first", 2), Route("second", 2)), user_id="a")
    assert await db_session.scalar(text("SELECT 1")) == 1


async def test_iterative_only_skips_subset_probe(db_session, monkeypatch):
    monkeypatch.setattr(settings, "vector_scan_timeout_ms", 3000)
    monkeypatch.setattr(settings, "vector_exact_limit", 0)
    await Repository(db_session).create_document(
        source="allowed",
        owner_id="a",
        chunks=[NewChunk(content="ok", chunk_index=0, embedding=[1.0] * 1536)],
    )
    searcher = VectorSearcher(db_session, Encoder())
    assert len(await searcher.search("q", user_id="a", top_k=1)) == 1
    assert searcher.scan_paths == ["iterative"]


async def test_zero_query_has_no_cosine_distance(monkeypatch):
    from unittest.mock import AsyncMock

    db_session = AsyncMock()
    from rag.providers.embeddings import InvalidEmbeddingError

    class ZeroEncoder:
        async def embed_text(self, texts):
            return [[0.0] * 1536]

    monkeypatch.setattr(settings, "vector_scan_timeout_ms", 3000)
    with pytest.raises(InvalidEmbeddingError):
        await VectorSearcher(db_session, ZeroEncoder()).search(
            "q", user_id="a", top_k=1
        )


async def test_shorter_server_deadline_is_not_extended(db_session, monkeypatch):
    from sqlalchemy.exc import DBAPIError

    from rag.retrieve.scanning import scan_budget

    monkeypatch.setattr(settings, "vector_scan_timeout_ms", 3000)
    await db_session.execute(text("SET LOCAL statement_timeout = 100"))
    with pytest.raises(DBAPIError) as failure:
        async with scan_budget(db_session, 10):
            await db_session.execute(text("SELECT pg_sleep(0.5)"))
    assert failure.value.orig.sqlstate == "57014"
    assert await db_session.scalar(text("SHOW statement_timeout")) == "100ms"
