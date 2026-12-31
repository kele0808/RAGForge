import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rag.config import settings
from rag.domain import ChunkHit
from rag.generate.answer import AnswerGenerator

pytestmark = pytest.mark.usefixtures("mock_model_permissions")


def hit(key, value):
    return ChunkHit(key, "doc", value, "policy", 2, 0.5)


async def test_budget_includes_serialized_references_and_never_splits_parent(
    monkeypatch,
):
    client = AsyncMock()
    msg = SimpleNamespace(content='{"selections":[{"n":1,"unit":1}]}', refusal=None)
    create = client.chat.completions.create
    create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=msg, finish_reason="stop")]
    )
    generator = AnswerGenerator(client)
    small = [hit("s", '中文"原文"。')]
    large = [hit("l", "允许。"), hit("e", "但是" + "例外" * 100)]
    args = {"question": "问题", "reference": "用户历史"}
    await generator.generate_groups(groups=[small], **args)
    budget = sum(
        len(m["content"].encode()) for m in create.await_args.kwargs["messages"]
    )
    monkeypatch.setattr(settings, "context_max_bytes", budget)
    answer = await generator.generate_groups(groups=[large, small], **args)
    assert answer.citations[0].chunk_id == "s"
    data = json.loads(create.await_args.kwargs["messages"][1]["content"])
    assert [p["text"] for p in data["passages"]] == [small[0].content]
    monkeypatch.setattr(settings, "context_max_bytes", budget - 1)
    create.reset_mock()
    answer = await generator.generate_groups(groups=[small], **args)
    assert answer.status == "no_evidence"
    create.assert_not_awaited()
