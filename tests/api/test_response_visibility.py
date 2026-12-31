"""Commit access changes from a different connection while a request is in flight."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import IPvAnyNetwork
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError

from rag.api.deps import get_client
from rag.config import settings
from rag.main import create_app
from rag.models.document import Document
from rag.retrieve.context import ContextReader
from rag.retrieve.rerank import FakeReranker
from rag.retrieve.service import RetrieveService
from rag.store.repository import NewChunk, Repository

pytestmark = pytest.mark.usefixtures("mock_model_permissions")


@pytest.fixture
async def pending(db_session, monkeypatch):
    monkeypatch.setattr(settings, "trusted_gateways", [IPvAnyNetwork("127.0.0.1")])
    repo = Repository(db_session)
    for name in ("policy", "background"):
        doc = await repo.create_document(
            owner_id="alice",
            source=f"{name}.md",
            chunks=[NewChunk(name, 0, [1.0] * 1536)],
        )

    app = create_app()
    model = AsyncMock()
    model.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[1.0] * settings.embedding_dim)]
    )
    app.dependency_overrides[get_client] = lambda: model
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://private",
            headers={"X-Authenticated-User": "alice"},
        ) as http,
    ):
        app.state.reranker = FakeReranker()
        yield http, model.chat.completions.create, doc


async def test_retrieve_discards_entire_stale_ranking(pending, db_session, monkeypatch):
    http, create, doc = pending
    retrieve = RetrieveService.retrieve

    async def withdraw(service, request):
        # The request has already read both rows in its own open transaction.
        hits = await retrieve(service, request)
        assert [hit.content for hit in hits] == ["policy", "background"]
        assert await Repository(db_session).soft_delete(doc, owner_id="alice")
        return hits

    monkeypatch.setattr(RetrieveService, "retrieve", withdraw)
    response = await http.post("/retrieve", json={"query": "policy"})
    assert response.json() == {"hits": []}
    create.assert_not_called()


@pytest.mark.parametrize("selected", [1, 2])
async def test_chat_rechecks_even_uncited_background(pending, db_session, selected):
    http, create, doc = pending

    async def transfer(**kwargs):
        assert "background" in kwargs["messages"][1]["content"]
        await db_session.execute(
            update(Document).where(Document.id == doc).values(owner_id="bob")
        )
        await db_session.commit()
        msg = SimpleNamespace(
            content=json.dumps({"selections": [{"n": selected, "unit": 1}]}),
            refusal=None,
        )
        return SimpleNamespace(
            choices=[SimpleNamespace(message=msg, finish_reason="stop")]
        )

    create.side_effect = transfer
    response = await http.post("/chat", json={"question": "policy"})
    assert response.json()["status"] == "no_evidence"
    assert not response.json()["citations"]
    assert "policy" not in response.text and "background" not in response.text
    create.assert_awaited_once()


async def test_retrieve_recheck_failure_is_redacted(pending, monkeypatch):
    http, *_ = pending
    monkeypatch.setattr(
        ContextReader,
        "matches_snapshot",
        AsyncMock(side_effect=SQLAlchemyError("secret")),
    )
    response = await http.post("/retrieve", json={"query": "policy"})
    assert response.status_code == 503
    assert "secret" not in response.text and "policy" not in response.text
