"""Deployment policy tests independent of local .env files."""

import pytest
from pydantic import ValidationError

from rag.config import Settings


def test_key_alone_does_not_allow_egress(monkeypatch):
    monkeypatch.delenv("MODEL_EGRESS_ALLOWED", raising=False)
    assert not Settings(_env_file=None, openai_api_key="offline").model_egress_allowed


@pytest.mark.parametrize(
    "value", ['["*"]', '["evaluation","typo"]', '{"evaluation":true}']
)
def test_invalid_policy_fails_startup(monkeypatch, value):
    monkeypatch.setenv("MODEL_EGRESS_ALLOWED", value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


async def test_each_embedding_batch_requires_permission(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from rag.config import settings
    from rag.providers.egress import EgressDenied
    from rag.providers.embeddings import Embedder

    monkeypatch.setenv("MODEL_EGRESS_ALLOWED", '["query_embedding"]')
    monkeypatch.setattr(
        settings, "model_egress_allowed", Settings(_env_file=None).model_egress_allowed
    )
    client = AsyncMock()

    async def revoke(model, input):
        monkeypatch.setattr(settings, "model_egress_allowed", frozenset())
        return SimpleNamespace(
            data=[SimpleNamespace(index=i, embedding=[1.0]) for i in range(len(input))]
        )

    client.embeddings.create.side_effect = revoke
    encoder = Embedder(client, "offline", 1, purpose="query_embedding")
    with pytest.raises(EgressDenied):
        await encoder.embed_text(["private"] * 65)
    client.embeddings.create.assert_awaited_once()
