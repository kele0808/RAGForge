from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import IPvAnyNetwork

from rag.api.dependencies import (
    authenticate_principal,
    get_client,
    get_graph_runner,
    get_pipeline,
    get_retrieve_service,
    get_session,
)
from rag.config import settings
from rag.main import create_app
from rag.retrieve.rerank import FakeReranker


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(settings, "trusted_gateways", [IPvAnyNetwork("127.0.0.1/32")])
    monkeypatch.setattr(settings, "api_requests_per_minute", 60)
    monkeypatch.setattr(settings, "max_upload_bytes", 262144)
    instance = create_app()
    instance.dependency_overrides[authenticate_principal] = lambda: None
    for dependency in (
        get_retrieve_service,
        get_graph_runner,
        get_session,
        get_pipeline,
    ):
        instance.dependency_overrides[dependency] = fake_dependency()
    instance.dependency_overrides[get_session]().info = {}
    return instance


def fake_dependency():
    service = AsyncMock()
    return lambda: service


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://private",
        headers={"X-Authenticated-User": "alice"},
    ) as http:
        yield http


@pytest.fixture
async def directory(db_session, monkeypatch, runtime_url):
    monkeypatch.setattr(settings, "database_url", runtime_url)
    from uuid import uuid4

    from rag.store.models import Principal

    ids = {subject: uuid4() for subject in ("alice", "bob")}
    db_session.add_all(
        Principal(id=key, tenant_id=uuid4(), subject=subject)
        for subject, key in ids.items()
    )
    await db_session.commit()
    return ids


@pytest.fixture
async def documents(db_session, monkeypatch):
    monkeypatch.setattr(settings, "trusted_gateways", [IPvAnyNetwork("127.0.0.1")])
    monkeypatch.setattr(settings, "max_binary_upload_bytes", 5 * 1024 * 1024)
    monkeypatch.setattr(settings, "max_upload_bytes", 256 * 1024)
    monkeypatch.setattr(settings, "api_requests_per_minute", 60)
    app = create_app()
    model = AsyncMock()

    async def embeddings(model, input):
        return SimpleNamespace(
            data=[
                SimpleNamespace(index=i, embedding=[1.0] * settings.embedding_dim)
                for i in range(len(input))
            ]
        )

    model.embeddings.create.side_effect = embeddings
    app.dependency_overrides[get_client] = lambda: model
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Authenticated-User": "alice", "Idempotency-Key": "attempt1"},
        ) as client,
    ):
        app.state.reranker = FakeReranker()
        yield client, model


@pytest.fixture
async def grant_reader(db_session, directory):
    from uuid import uuid4

    from sqlalchemy import text

    async def grant(document_id):
        GRANT = """SELECT public.grant_department_read(:dept, :doc, statement_timestamp(),
            statement_timestamp() + interval '1 hour', 'approved')"""
        params = {
            "doc": document_id,
            "dept": uuid4(),
            "owner": directory["alice"],
            "reader": uuid4(),
            "outsider": directory["bob"],
        }
        for statement in (
            "INSERT INTO principals SELECT :reader, tenant_id, 'reader', true FROM principals WHERE id=:owner",
            "INSERT INTO departments SELECT :dept, tenant_id FROM principals WHERE id=:owner",
            "INSERT INTO department_members SELECT :dept, tenant_id, :reader FROM principals WHERE id=:owner",
            "INSERT INTO department_managers SELECT :dept, tenant_id, :owner, session_user, (SELECT oid FROM pg_catalog.pg_roles WHERE rolname=session_user) FROM principals WHERE id=:owner",
        ):
            await db_session.execute(text(statement), params)
        params["grant_id"] = await db_session.scalar(text(GRANT), params)
        await db_session.commit()
        return params

    return grant
