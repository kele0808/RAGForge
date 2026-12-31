"""Provider usage accounting must never retain message content or bill guessed tokens."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rag.config import Settings, settings
from rag.providers.egress import EgressDenied
from rag.providers.usage import invoke_model


@pytest.fixture
def prices(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="rag.providers.usage")
    config = Settings(
        model_prices={
            "example": {
                "version": "fixture-v1",
                "input_usd": "2",
                "cached_usd": "1",
                "output_usd": "5",
            }
        }
    )
    monkeypatch.setattr(settings, "model_prices", config.model_prices)


async def test_discount_applies_only_to_confirmed_cached_tokens(
    prices, mock_model_permissions, caplog
):
    usage = SimpleNamespace(
        prompt_tokens=100,
        completion_tokens=10,
        prompt_tokens_details=SimpleNamespace(cached_tokens=40),
    )
    client = AsyncMock(return_value=SimpleNamespace(usage=usage))
    await invoke_model(
        "answer_generation", client, model="example", messages=["secret"]
    )
    assert "estimated_usd=0.000210000000" in caplog.text
    assert "price_version=fixture-v1" in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.parametrize("cached", [None, True, 101, -1])
async def test_bad_breakdown_is_unpriced(
    prices, mock_model_permissions, caplog, cached
):
    usage = SimpleNamespace(
        prompt_tokens=100,
        completion_tokens=0,
        prompt_tokens_details=SimpleNamespace(cached_tokens=cached),
    )
    await invoke_model(
        "history_rewrite",
        AsyncMock(return_value=SimpleNamespace(usage=usage)),
        model="example",
    )
    assert "estimated_usd=unknown" in caplog.text


async def test_denied_call_does_not_emit_usage(prices, monkeypatch, caplog):
    monkeypatch.setattr(settings, "model_egress_allowed", frozenset())
    call = AsyncMock()
    with pytest.raises(EgressDenied):
        await invoke_model("evaluation", call, model="example")
    call.assert_not_called()
    assert not caplog.records


@pytest.mark.parametrize("error", [TimeoutError, asyncio.CancelledError])
async def test_unknown_cost_after_interruption(
    prices, mock_model_permissions, caplog, error
):
    with pytest.raises(error):
        await invoke_model(
            "query_embedding",
            AsyncMock(side_effect=error("sensitive")),
            model="example",
        )
    assert "estimated_usd=unknown" in caplog.text
    assert "sensitive" not in caplog.text


@pytest.mark.parametrize("total,audio", [(100, 0), (12, 1)])
async def test_inconsistent_or_nontext_usage_is_not_priced(
    prices, mock_model_permissions, caplog, total, audio
):
    usage = SimpleNamespace(
        prompt_tokens=10,
        completion_tokens=2,
        total_tokens=total,
        prompt_tokens_details=SimpleNamespace(cached_tokens=0, audio_tokens=audio),
    )
    await invoke_model(
        "answer_generation",
        AsyncMock(return_value=SimpleNamespace(usage=usage)),
        model="example",
    )
    assert "estimated_usd=unknown" in caplog.text


async def test_sdk_timeout_is_classified(prices, mock_model_permissions, caplog):
    import httpx
    from openai import APITimeoutError

    error = APITimeoutError(request=httpx.Request("POST", "https://example.invalid"))
    with pytest.raises(APITimeoutError):
        await invoke_model(
            "document_embedding", AsyncMock(side_effect=error), model="example"
        )
    assert "result=timeout" in caplog.text


async def test_concurrent_embedding_batch_events(
    prices, mock_model_permissions, caplog
):
    from rag.providers.embeddings import Embedder

    async def batch(model, input):
        await asyncio.sleep(0)
        return SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=len(input), total_tokens=len(input)),
            data=[SimpleNamespace(index=i, embedding=[1.0]) for i in range(len(input))],
        )

    client = AsyncMock()
    client.embeddings.create.side_effect = batch

    def encode(key, n):
        return Embedder(
            client, "example", 1, purpose="document_embedding", request_id=key * 32
        ).embed_text(["secret"] * n)

    await asyncio.gather(encode("a", 65), encode("b", 2))
    events = [r.getMessage() for r in caplog.records if r.name == "rag.providers.usage"]
    assert len(events) == 3
    for key, usd in (("a", "0.000128"), ("a", "0.000002"), ("b", "0.000004")):
        assert any(
            key * 32 in event and "estimated_usd=" + usd in event for event in events
        )
