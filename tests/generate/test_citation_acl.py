"""Exercise actual SQL, retrieval, SDK serialization and evidence binding offline."""

import json
from unittest.mock import AsyncMock

import pytest
from openai import AsyncOpenAI, DefaultAsyncHttpxClient
from sqlalchemy import func, update

from rag.config import settings
from rag.generate.answer import AnswerGenerator
from rag.qa import ask
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.rerank import FakeReranker
from rag.retrieve.service import RetrieveService
from rag.retrieve.vector import VectorSearcher
from rag.store.models import Document
from rag.store.repository import NewChunk, Repository

pytestmark = pytest.mark.usefixtures("mock_model_permissions")

# LangGraph and the SDK can install different HTTPX generations side by side.
try:
    import httpx2 as httpx
except ImportError:
    import httpx
else:
    if not issubclass(DefaultAsyncHttpxClient, httpx.AsyncClient):
        import httpx


async def test_only_visible_evidence_crosses_generation_boundary(db_session):
    repo = Repository(db_session)
    vector = [1.0] * settings.embedding_dim
    for owner, source in [
        ("bob", "foreign"),
        ("alice", "deleted"),
        ("alice", "allowed"),
    ]:
        doc_id = await repo.create_document(
            owner_id=owner,
            source=source,
            chunks=[NewChunk(f"policy {source}。无需证明。", 0, vector, page=7)],
        )
        if source == "deleted":
            await db_session.execute(
                update(Document)
                .where(Document.id == doc_id)
                .values(deleted_at=func.now())
            )
    allowed = (await repo.get_chunks_by_document(doc_id))[0]
    embedder = AsyncMock()
    embedder.embed_text.return_value = [vector]
    service = RetrieveService(
        LexicalSearcher(db_session),
        VectorSearcher(db_session, embedder),
        FakeReranker(),
    )
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "created": 1,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": '{"selections":[{"n":1,"unit":2}]}',
                        },
                    }
                ],
            },
        )

    async with AsyncOpenAI(
        api_key="offline",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    ) as client:
        generator = AnswerGenerator(client)
        answer = await ask(
            "policy", user_id="alice", retriever=service, generator=generator
        )
        empty = await ask(
            "policy", user_id="nobody", retriever=service, generator=generator
        )

    assert empty.status == "no_evidence" and len(requests) == 1
    data = json.loads(requests[0]["messages"][1]["content"])
    assert [item["text"] for item in data["passages"]] == [
        "policy allowed。",
        "无需证明。",
    ]
    assert answer.text == f"{allowed.content}[1]"
    (cite,) = answer.citations
    assert (cite.document_id, cite.chunk_id, cite.page, cite.source) == (
        str(doc_id),
        str(allowed.id),
        7,
        "allowed",
    )
    assert allowed.content[slice(*cite.chunk_range)] == cite.quote


async def test_standalone_sql_ask_expands_and_rechecks_parent(db_session, monkeypatch):
    from types import SimpleNamespace

    from rag.domain import ChunkHit

    repo = Repository(db_session)
    vector = [1.0] * settings.embedding_dim
    doc = await repo.create_document(
        owner_id="alice",
        source="terms",
        chunks=[
            NewChunk(t, i, vector, 1, 0, i * 10, "structure-v1")
            for i, t in enumerate(["允许。", "试用期除外。"])
        ],
    )
    row = (await repo.get_chunks_by_document(doc))[0]
    seed = ChunkHit(str(row.id), str(doc), row.content, "terms", 1, 1.0)
    service = RetrieveService(
        LexicalSearcher(db_session), VectorSearcher(db_session, AsyncMock()), None
    )
    monkeypatch.setattr(service, "retrieve", AsyncMock(return_value=[seed]))
    client = AsyncMock()
    message = SimpleNamespace(content='{"selections":[{"n":1,"unit":1}]}', refusal=None)
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")]
    )

    async def query():
        return await ask(
            "报销",
            user_id="alice",
            retriever=service,
            generator=AnswerGenerator(client),
        )

    assert (await query()).text == "允许。[1]\n试用期除外。[2]"

    async def withdraw(**kwargs):
        await db_session.execute(
            update(Document).where(Document.id == doc).values(deleted_at=func.now())
        )
        await db_session.commit()
        return client.chat.completions.create.return_value

    client.chat.completions.create.side_effect = withdraw
    assert (await query()).status == "no_evidence"
    assert (await query()).status == "no_evidence"
    assert client.chat.completions.create.await_count == 2
