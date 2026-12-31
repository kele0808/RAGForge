from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import IPvAnyNetwork

from rag.api.deps import (
    authenticate_principal,
    get_graph_runner,
    get_pipeline,
    get_retrieve_service,
    get_session,
)
from rag.config import settings
from rag.main import create_app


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
async def directory(db_session):
    from uuid import uuid4

    from rag.models.document import Principal

    ids = {subject: uuid4() for subject in ("alice", "bob")}
    db_session.add_all(
        Principal(id=key, tenant_id=uuid4(), subject=subject)
        for subject, key in ids.items()
    )
    await db_session.commit()
    return ids
