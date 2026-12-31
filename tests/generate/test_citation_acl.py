"""Exercise actual SQL, retrieval, SDK serialization and evidence binding offline."""

import json
from unittest.mock import AsyncMock

import pytest
from openai import AsyncOpenAI, DefaultAsyncHttpxClient
from sqlalchemy import func, update

from rag.config import settings
from rag.generate.answer import AnswerGenerator
from rag.models.document import Document
from rag.qa import ask
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.rerank import FakeReranker
from rag.retrieve.service import RetrieveService
from rag.retrieve.vector import VectorSearcher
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
    assert answer.text == "无需证明。[1]"
    (cite,) = answer.citations
    assert (cite.document_id, cite.chunk_id, cite.page, cite.source) == (
        str(doc_id),
        str(allowed.id),
        7,
        "allowed",
    )
    assert allowed.content[slice(*cite.chunk_range)] == cite.quote
