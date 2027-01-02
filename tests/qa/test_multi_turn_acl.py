"""A historical answer never grants access to a withdrawn source."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, update

from rag.config import settings
from rag.domain import ChunkHit
from rag.generate.answer import AnswerGenerator
from rag.graph import run_rag
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.rerank import FakeReranker
from rag.retrieve.service import RetrieveService
from rag.retrieve.vector import VectorSearcher
from rag.store.models import Document
from rag.store.repository import NewChunk, Repository

pytestmark = pytest.mark.usefixtures("mock_model_permissions")


def _model(content):
    client = AsyncMock()
    message = SimpleNamespace(content=content, refusal=None)
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")]
    )
    return client


async def test_retrieve_again_after_document_is_withdrawn(db_session):
    repo = Repository(db_session)
    vector = [1.0] * settings.embedding_dim
    ids = {}
    for owner in ("alice", "bob"):
        ids[owner] = await repo.create_document(
            owner_id=owner,
            source=f"{owner}.md",
            chunks=[NewChunk(f"policy for {owner}", 0, vector)],
        )
    embedder = AsyncMock()
    embedder.embed_text.side_effect = [[vector], [vector, vector]]
    service = RetrieveService(
        LexicalSearcher(db_session),
        VectorSearcher(db_session, embedder),
        FakeReranker(),
    )
    client = _model('{"selections":[{"n":1,"unit":1}]}')
    args = {
        "user_id": "alice",
        "retriever": service,
        "generator": AnswerGenerator(client),
    }
    first = await run_rag(question="policy", **args)
    assert first.text == "policy for alice[1]"
    await db_session.execute(
        update(Document)
        .where(Document.id == ids["alice"])
        .values(deleted_at=func.now())
    )
    await db_session.commit()
    followup = await run_rag(
        question="再说一次呢",
        history=[
            {"role": "user", "content": "policy"},
            {"role": "assistant", "content": first.text},
        ],
        rewrite_client=_model('{"user_turn":1}'),
        **args,
    )
    assert followup.status == "no_evidence" and not followup.citations
    assert embedder.embed_text.await_count == 2
    embedder.embed_text.assert_awaited_with(["再说一次呢", "policy\n再说一次呢"])
    assert client.chat.completions.create.await_count == 1


async def test_compatible_mode_rechecks_acl_without_strict_identifier_gate():
    reader = AsyncMock()
    reader.expand.return_value = []
    retriever = AsyncMock()
    retriever.retrieve.return_value = []
    await run_rag(
        user_id="alice",
        question="ADX-157",
        retriever=retriever,
        context_reader=reader,
        generator=AnswerGenerator(_model("未找到"), mode="compatible"),
    )
    reader.expand.assert_awaited_once_with(
        [], user_id="alice", verify_identifiers=False
    )


async def test_compatible_output_requires_only_the_packed_context(monkeypatch):
    """Free text can depend on uncited evidence, but never on skipped groups."""
    monkeypatch.setattr(settings, "context_max_bytes", 2048)
    skipped = ChunkHit("s", "doc", "x" * 3000, "private", None, 0.9)
    used = ChunkHit("u", "doc", "terms", "private", None, 0.8)
    reader = AsyncMock()
    reader.expand.return_value = [[skipped], [used]]
    reader.matches_snapshot.return_value = False
    retriever = AsyncMock()
    retriever.retrieve.return_value = [skipped, used]
    model = _model("private answer without citations")
    result = await run_rag(
        user_id="alice",
        question="policy",
        retriever=retriever,
        context_reader=reader,
        generator=AnswerGenerator(model, mode="compatible"),
    )
    model.chat.completions.create.assert_awaited_once()
    reader.matches_snapshot.assert_awaited_once_with((used,), user_id="alice")
    assert result.status == "no_evidence" and "private" not in result.text


async def test_repacked_context_is_rechecked_before_disclosure(monkeypatch):
    from rag.generate.context import pack_context

    monkeypatch.setattr(settings, "context_repack_targets", True)

    q = "A-1 B-2"
    chunks = [
        ChunkHit(str(i), "doc", text, "policy", None, 1.0)
        for i, text in enumerate(["A-1 " + "x" * 100, "A-1", "例外", "B-2"])
    ]
    groups = [chunks[:1], chunks[1:3], chunks[3:]]
    monkeypatch.setattr(
        settings, "context_max_bytes", pack_context(q, groups[:1]).input_bytes
    )
    reader = AsyncMock()
    reader.expand.return_value = groups
    reader.matches_snapshot.return_value = False
    retriever = AsyncMock()
    retriever.retrieve.return_value = chunks
    model = _model('{"selections":[{"n":1,"unit":1},{"n":3,"unit":1}]}')
    result = await run_rag(
        user_id="alice",
        question=q,
        retriever=retriever,
        context_reader=reader,
        generator=AnswerGenerator(model),
    )
    model.chat.completions.create.assert_awaited_once()
    reader.matches_snapshot.assert_awaited_once_with(tuple(chunks[1:]), user_id="alice")
    assert result.status == "no_evidence" and not result.citations
