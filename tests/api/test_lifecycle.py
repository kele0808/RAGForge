"""Real database, application lifecycle and graph with offline model responses."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import IPvAnyNetwork

from rag.api.dependencies import get_client
from rag.config import settings
from rag.main import create_app

pytestmark = pytest.mark.usefixtures("mock_model_permissions", "directory")


async def test_gateway_to_postgres_round_trip(db_session, monkeypatch):
    monkeypatch.setattr(settings, "trusted_gateways", [IPvAnyNetwork("127.0.0.1")])
    monkeypatch.setattr(settings, "api_requests_per_minute", 60)
    monkeypatch.setattr(settings, "openai_api_key", "offline")
    app = create_app()
    model = AsyncMock()
    model.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[1.0] * settings.embedding_dim)]
    )
    msg = SimpleNamespace(content='{"selections":[{"n":1,"unit":1}]}', refusal=None)
    model.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="stop", message=msg)]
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
        assert (await http.get("/ready")).status_code == 200

        async def upload(raw):
            return await http.post(
                "/documents",
                files={"file": ("rules.md", raw)},
                headers={"Idempotency-Key": "unique1"},
            )

        for invalid in [b" ", b"\xff", b"a\x00b"]:
            assert (await upload(invalid)).status_code == 422
        assert (await upload(b"# a\n" * 513)).status_code == 413
        model.embeddings.create.assert_not_called()
        first = await upload(b"policy")
        assert first.status_code == 201
        assert (await upload(b"policy")).json() == first.json()
        assert (await upload(b"changed")).json()["code"] == "idempotency_mismatch"
        assert model.embeddings.create.await_count == 1
        document_id = first.json()["document_id"]
        delete_path = f"/documents/{document_id}"
        chat = {"question": "policy"}
        query = {"query": "policy"}
        hits = (await http.post("/retrieve", json=query)).json()["hits"]
        assert hits[0]["document_id"] == document_id
        answer = (await http.post("/chat", json=chat)).json()
        assert answer["text"] == "policy[1]"
        assert answer["citations"][0]["chunk_id"] == hits[0]["chunk_id"]
        foreign = {"X-Authenticated-User": "bob"}
        assert (await http.delete(delete_path, headers=foreign)).status_code == 404
        assert (await http.post("/retrieve", json=query, headers=foreign)).json()[
            "hits"
        ] == []
        deleted = await http.delete(delete_path)
        assert deleted.status_code == 204 and deleted.content == b""
        assert (await http.delete(delete_path)).status_code == 404
        assert (await http.post("/retrieve", json=query)).json()["hits"] == []
        assert (await http.post("/chat", json=chat)).json()["status"] == "no_evidence"
        assert model.chat.completions.create.await_count == 1
        assert (await upload(b"policy")).status_code == 409
    assert app.state.client.is_closed()


async def test_invalid_provider_batch_rolls_back_and_can_retry(db_session, monkeypatch):
    monkeypatch.setattr(settings, "trusted_gateways", [IPvAnyNetwork("127.0.0.1")])
    app = create_app()
    model = AsyncMock()
    app.dependency_overrides[get_client] = lambda: model
    model.embeddings.create.return_value = SimpleNamespace(data=[])
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://private",
            headers={"X-Authenticated-User": "alice", "Idempotency-Key": "retry"},
        ) as http,
    ):
        files = {"file": ("rules.md", b"a" * 800 + b" " * 800 + b"b")}
        assert (await http.post("/documents", files=files)).status_code == 502
        model.embeddings.create.return_value.data = [
            SimpleNamespace(index=i, embedding=[1.0] * settings.embedding_dim)
            for i in (1, 0)
        ]
        retry = await http.post("/documents", files=files)
        assert retry.status_code == 201
        assert retry.json()["chunk_count"] == 2


async def test_shared_service_refuses_migration_login(db_session, monkeypatch):
    monkeypatch.setattr(settings, "department_sharing_enabled", True)
    monkeypatch.setattr(
        settings,
        "database_url",
        db_session.bind.url.render_as_string(hide_password=False),
    )
    app = create_app()
    with pytest.raises(RuntimeError, match="row security"):
        async with app.router.lifespan_context(app):
            pytest.fail("privileged service started")


async def test_shared_service_accepts_restricted_login(monkeypatch):
    monkeypatch.setattr(settings, "department_sharing_enabled", True)
    app = create_app()
    async with app.router.lifespan_context(app):
        assert app.state.sessions is not None


@pytest.mark.parametrize(
    "change",
    [
        "GRANT INSERT ON public.department_members TO {}",
        "GRANT UPDATE(active) ON public.principals TO {}",
        "REVOKE EXECUTE ON FUNCTION public.upload_withdrawn(text[]) FROM {}",
        "REVOKE SELECT ON public.legacy_bindings FROM {}",
    ],
)
async def test_unsafe_directory_or_incomplete_role_refused(
    db_session, monkeypatch, runtime_url, change
):
    from sqlalchemy import text
    from sqlalchemy.engine import make_url

    monkeypatch.setattr(settings, "department_sharing_enabled", True)
    login = make_url(runtime_url).username
    assert login.startswith("rag_test_api_") and login.isidentifier()
    await db_session.execute(text(change.format(login)))
    await db_session.commit()
    try:
        app = create_app()
        with pytest.raises(RuntimeError, match="row security"):
            async with app.router.lifespan_context(app):
                pytest.fail("unsafe or incomplete role accepted")
    finally:
        inverse = (
            change.replace("GRANT ", "REVOKE ").replace(" TO ", " FROM ")
            if change.startswith("GRANT")
            else change.replace("REVOKE ", "GRANT ").replace(" FROM ", " TO ")
        )
        await db_session.execute(text(inverse.format(login)))
        await db_session.commit()


async def test_replay_count_uses_same_snapshot_as_document(documents, db_session):
    import psycopg
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from rag.store.models import Document

    http, model = documents
    files = {"file": ("a.md", b"private")}
    first = await http.post("/documents", files=files)
    assert first.status_code == 201
    withdrawn = []

    def withdraw(session, row):
        # Commit on a different connection after ORM materialization and before
        # any subsequent count statement. READ COMMITTED must not mix snapshots.
        if isinstance(row, Document) and not withdrawn:
            url = db_session.bind.url.set(drivername="postgresql")
            with psycopg.connect(url.render_as_string(hide_password=False)) as conn:
                conn.execute(
                    "UPDATE documents SET deleted_at=now() WHERE id=%s", (row.id,)
                )
            withdrawn.append(row.id)

    event.listen(Session, "loaded_as_persistent", withdraw)
    try:
        replay = await http.post("/documents", files=files)
    finally:
        event.remove(Session, "loaded_as_persistent", withdraw)
    assert withdrawn
    assert replay.json() == first.json()
    assert (await http.post("/documents", files=files)).status_code == 409
    model.embeddings.create.assert_awaited_once()


async def test_model_usage_is_correlated_across_isolated_graph(documents, caplog):
    import logging

    http, model = documents

    def choice(content):
        message = SimpleNamespace(content=content, refusal=None)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="stop")]
        )

    model.chat.completions.create.side_effect = [
        choice('{"user_turn":1}'),
        choice('{"selections":[{"n":1,"unit":1}]}'),
    ]
    with caplog.at_level(logging.INFO, logger="rag.providers.usage"):
        upload = await http.post(
            "/documents", files={"file": ("secret.md", b"private policy.")}
        )
        assert upload.status_code == 201
        answer = await http.post(
            "/chat",
            json={
                "question": "policy",
                "history": [{"role": "user", "content": "private"}],
            },
        )
    assert answer.json()["status"] == "extracted"
    events = [r.getMessage() for r in caplog.records if r.name == "rag.providers.usage"]
    assert len(events) == 4
    for i, purpose in enumerate(
        (
            "document_embedding",
            "history_rewrite",
            "query_embedding",
            "answer_generation",
        )
    ):
        assert f"purpose={purpose}" in events[i]
        assert (upload if i == 0 else answer).headers["x-request-id"] in events[i]
        assert "private" not in events[i] and "secret" not in events[i]
        assert "estimated_usd=unknown" in events[i]
