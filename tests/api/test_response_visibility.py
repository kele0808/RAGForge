"""Commit access changes from a different connection while a request is in flight."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import IPvAnyNetwork
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError

from rag.api.dependencies import get_client
from rag.config import settings
from rag.main import create_app
from rag.retrieve.context import ContextReader
from rag.retrieve.rerank import FakeReranker
from rag.retrieve.service import RetrieveService
from rag.store.models import Document
from rag.store.repository import NewChunk, Repository

pytestmark = pytest.mark.usefixtures("mock_model_permissions", "directory")


@pytest.fixture
async def pending(db_session, monkeypatch, directory):
    monkeypatch.setattr(settings, "trusted_gateways", [IPvAnyNetwork("127.0.0.1")])
    repo = Repository(db_session)
    for name in ("policy", "background"):
        doc = await repo.create_document(
            owner_id="alice",
            source=f"{name}.md",
            chunks=[NewChunk(name, 0, [1.0] * 1536)],
        )

    await db_session.execute(update(Document).values(principal_id=directory["alice"]))
    await db_session.commit()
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


async def test_retrieve_discards_entire_stale_ranking(
    pending, db_session, monkeypatch, directory
):
    http, create, doc = pending
    retrieve = RetrieveService.retrieve

    async def withdraw(service, request):
        # The request has already read both rows in its own open transaction.
        hits = await retrieve(service, request)
        assert [hit.content for hit in hits] == ["policy", "background"]
        from rag.store.row_security import bind_transactions

        bind_transactions(db_session, f"principal/{directory['alice']}")
        assert await Repository(db_session).soft_delete(
            doc, owner_id=f"principal/{directory['alice']}"
        )
        return hits

    monkeypatch.setattr(RetrieveService, "retrieve", withdraw)
    response = await http.post("/retrieve", json={"query": "policy"})
    assert response.json() == {"hits": []}
    create.assert_not_called()


@pytest.mark.parametrize("selected", [1, 2])
async def test_chat_rechecks_even_uncited_background(
    pending, db_session, selected, directory
):
    http, create, doc = pending

    async def transfer(**kwargs):
        assert "background" in kwargs["messages"][1]["content"]
        await db_session.execute(
            update(Document)
            .where(Document.id == doc)
            .values(principal_id=directory["bob"])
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


async def test_revoked_membership_discards_answer_and_denies_next_request(
    pending, db_session
):
    from sqlalchemy import text

    http, create, _ = pending

    async def revoke(**kwargs):
        await db_session.execute(
            text("UPDATE principals SET active=false WHERE subject='alice'")
        )
        await db_session.commit()
        message = SimpleNamespace(
            content='{"selections":[{"n":1,"unit":1}]}', refusal=None
        )
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="stop")]
        )

    create.side_effect = revoke
    response = await http.post("/chat", json={"question": "policy"})
    assert response.json()["status"] == "no_evidence"
    assert "policy" not in response.text
    assert (await http.post("/chat", json={"question": "policy"})).status_code == 403
    create.assert_awaited_once()


@pytest.mark.parametrize(
    "mutation",
    [
        "DELETE FROM principals",
        "UPDATE principals SET active=true",
        "UPDATE principals SET tenant_id=gen_random_uuid()",
        "UPDATE principals SET subject='new'",
    ],
)
async def test_revocation_is_terminal(db_session, mutation):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    await db_session.execute(
        text("UPDATE principals SET active=false WHERE subject='alice'")
    )
    with pytest.raises(DBAPIError, match="principal cannot be reused"):
        await db_session.execute(text(mutation + " WHERE subject='alice'"))


async def test_partial_binding_cannot_split_one_legacy_owner(db_session, directory):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    repo = Repository(db_session)
    old = await repo.create_document(owner_id="old", source="first", chunks=[])
    other = await repo.create_document(owner_id="old", source="second", chunks=[])
    await db_session.execute(
        update(Document)
        .where(Document.id == other)
        .values(principal_id=directory["bob"])
    )
    with pytest.raises(DBAPIError, match="mixed ownership"):
        await db_session.execute(
            text("SELECT bind_legacy_documents('old', :target, :ids)"),
            {"target": directory["alice"], "ids": [old]},
        )
