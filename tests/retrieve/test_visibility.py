"""A document must pass the same visibility rules in both SQL searches."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from rag.config import settings
from rag.models.document import Document
from rag.retrieve.acl import visible_clause
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.vector import VectorSearcher
from rag.store.repository import NewChunk, Repository


async def test_visibility_is_fail_closed(db_session):
    db_session.add_all(
        [
            Document(owner_id="alice", source=status, status=status)
            for status in ["deleted", "pending", "ready", "failed"]
        ]
    )
    await db_session.flush()
    visible = select(Document.source).where(visible_clause("alice"))
    assert (await db_session.scalars(visible)).all() == ["ready"]


async def test_blank_identity_fails_before_embedding(db_session):
    embedder = AsyncMock()
    with pytest.raises(ValueError, match="user_id"):
        await VectorSearcher(db_session, embedder).search(
            "policy", user_id=" ", top_k=8
        )
    embedder.embed_text.assert_not_called()


async def test_deleted_ready_document_is_not_searchable(db_session):
    vector = [1.0] * settings.embedding_dim
    repo = Repository(db_session)
    doc_id = await repo.create_document(
        source="deleted.md", owner_id="alice", chunks=[NewChunk("policy", 0, vector)]
    )
    document = await repo.get_document(doc_id)
    assert document.status == "ready"
    document.deleted_at = func.now()
    await db_session.flush()

    embedder = AsyncMock()
    embedder.embed_text.return_value = [vector]
    for searcher in [LexicalSearcher(db_session), VectorSearcher(db_session, embedder)]:
        assert await searcher.search("policy", user_id="alice", top_k=8) == []
