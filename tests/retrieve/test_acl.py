import pytest

from rag.config import settings
from rag.domain import RetrieveRequest
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.rerank import FakeReranker
from rag.retrieve.service import RetrieveService
from rag.retrieve.vector import VectorSearcher
from rag.store.repository import NewChunk, Repository


class FakeEmbedder:
    async def embed_text(self, texts: list[str]) -> list[list[float]]:
        return [[1.0] * settings.embedding_dim] * len(texts)


def _ones() -> list[float]:
    return [1.0] * settings.embedding_dim


def _neg_ones() -> list[float]:
    return [-1.0] * settings.embedding_dim


async def _two_users(db_session) -> RetrieveService:
    repo = Repository(db_session)
    await repo.create_document(
        source="a.md",
        owner_id="user-1",
        chunks=[
            NewChunk(content="alpha-secret-token", chunk_index=0, embedding=_neg_ones())
        ],
    )
    await repo.create_document(
        source="b.md",
        owner_id="user-2",
        chunks=[
            NewChunk(content="beta-secret-token", chunk_index=0, embedding=_ones())
        ],
    )
    return RetrieveService(
        lexical=LexicalSearcher(db_session),
        vector=VectorSearcher(db_session, FakeEmbedder()),
        reranker=FakeReranker(),
    )


@pytest.mark.asyncio
async def test_only_visible_candidates_reach_model(db_session, monkeypatch):
    monkeypatch.setattr(settings, "rerank_candidates", 50)
    monkeypatch.setattr(settings, "rerank_timeout_seconds", 2.0)
    svc = await _two_users(db_session)
    await Repository(db_session).create_document(
        source="other.md",
        owner_id="user-1",
        chunks=[NewChunk(content="other", chunk_index=0, embedding=_ones())],
    )
    seen = []

    def record(query: str, contents: list[str]) -> list[float]:
        seen.extend(contents)
        return [0.0] * len(contents)

    monkeypatch.setattr(svc.reranker, "_score", record)
    await svc.retrieve(RetrieveRequest(user_id="user-1", query="beta-secret-token"))
    assert sorted(seen) == ["alpha-secret-token", "other"]


@pytest.mark.asyncio
async def test_user_a_sees_own_token(db_session):
    svc = await _two_users(db_session)
    hits = await svc.retrieve(
        RetrieveRequest(user_id="user-1", query="alpha-secret-token")
    )
    contents = [h.content for h in hits]
    assert any("alpha-secret-token" in content for content in contents)
    assert all("beta-secret-token" not in content for content in contents)


@pytest.mark.asyncio
async def test_user_cannot_see_user_b_even_if_lexical_matches(db_session):
    await _two_users(db_session)
    hits = await LexicalSearcher(db_session).search(
        "beta-secret-token",
        user_id="user-1",
    )
    assert hits == []


@pytest.mark.asyncio
async def test_blank_user_id_raises(db_session):
    svc = await _two_users(db_session)
    with pytest.raises(ValueError, match="required"):
        await svc.retrieve(RetrieveRequest(user_id=" ", query="alpha-secret-token"))


@pytest.mark.asyncio
async def test_user_a_vector_cannot_return_closer_foreign_chunk(db_session):
    await _two_users(db_session)
    hits = await VectorSearcher(db_session, FakeEmbedder()).search(
        "beta-secret-token", user_id="user-1", top_k=8
    )
    assert all("beta-secret-token" not in h.content for h in hits)
