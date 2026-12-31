"""A correctly quoted passage about a different subject must not pass the gate."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rag.config import settings
from rag.domain import ChunkHit
from rag.generate.answer import AnswerGenerator
from rag.generate.context import pack_context

pytestmark = pytest.mark.usefixtures("mock_model_permissions")


def generator(*selected, mode="strict"):
    model = AsyncMock()
    raw = json.dumps({"selections": [{"n": n, "unit": u} for n, u in selected]})
    msg = SimpleNamespace(content=raw if mode == "strict" else "参考[1]", refusal=None)
    model.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=msg, finish_reason="stop")]
    )
    return AnswerGenerator(model, mode=mode)


def hit(text):
    return ChunkHit(text, "d", text, "ADX-157.md", None, 1.0)


@pytest.mark.parametrize(
    "question,reference",
    [
        ("ADX-157 怎么了", "ADX-156"),
        ("它呢", "ADX-157 怎么了"),
        ("比较 ADX-156、XYZ-157 和 ADX-157", ""),
    ],
)
async def test_wrong_or_partial_target_skips_completion(question, reference):
    gen = generator((1, 1))
    answer = await gen.generate(
        question, [hit("ADX-156 和 XYZ-157。ADX-1570。")], reference=reference
    )
    assert answer.status == "no_evidence" and not answer.citations
    gen.client.chat.completions.create.assert_not_called()


async def test_only_units_visible_after_packing_count(monkeypatch):
    q = "比较 X-1 和 X-2"
    groups = [[hit("X-1。")], [hit("X-2。")]]
    monkeypatch.setattr(
        settings, "context_max_bytes", pack_context(q, groups[:1]).input_bytes
    )
    gen = generator((1, 1))
    assert (await gen.generate_groups(q, groups)).status == "no_evidence"
    gen.client.chat.completions.create.assert_not_called()


async def test_incomplete_selections_reject_entire_answer_and_retain_explicit_compatibility():
    q = "对比 ADX-156 与 ADX-157"
    chunks = [hit("ADX-156 已结案。后续处理。"), hit("adx-157待审批。")]
    answer = await generator((1, 1), (1, 2)).generate(q, chunks)
    assert answer.status == "invalid_evidence" and not answer.citations
    assert "已结案" not in answer.text
    complete = await generator((1, 1), (2, 1)).generate(q, chunks)
    assert complete.status == "extracted" and len(complete.citations) == 2
    assert (await generator().generate(q, chunks)).status == "no_evidence"
    assert (
        await generator(mode="compatible").generate(q, chunks[:1])
    ).status == "unverified"


async def test_current_id_overrides_old_topic():
    assert (
        await generator((1, 1)).generate(
            "ADX-157 呢", [hit("ADX-157 退款。")], reference="ADX-156"
        )
    ).status == "extracted"
