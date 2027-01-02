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


@pytest.mark.parametrize(
    "q,ref", [("比较 A-01 与 B-2", "Z-3"), ("比较它们", "A-01 与 B-2")]
)
async def test_repack_intact_groups_at_exact_wire_budget(monkeypatch, q, ref):
    monkeypatch.setattr(settings, "context_repack_targets", True)
    second = [hit('A-01 "条款"。')] + [hit(f"例外{i}。") for i in range(8)]
    last = [hit("B-2。")]
    expected = pack_context(q, [second, last], reference=ref)
    budget = expected.input_bytes
    overhead = pack_context(q, [[hit("A-01 ")]], reference=ref).input_bytes
    first = [hit("A-01 " + "x" * (budget - overhead - 2))]
    assert pack_context(q, [first, last], reference=ref).input_bytes > budget
    assert pack_context(q, [first], reference=ref).input_bytes <= budget
    assert pack_context(q, [first, second], reference=ref).input_bytes > budget
    groups = [first, second, last]
    monkeypatch.setattr(settings, "context_max_bytes", budget)
    assert pack_context(q, groups, reference=ref).chunks == expected.chunks
    answer = await generator((1, 1), (10, 1)).generate_groups(q, groups, reference=ref)
    assert [c.chunk_id for c in answer.citations] == [h.chunk_id for h in second + last]
    monkeypatch.setattr(settings, "context_max_bytes", budget - 1)
    gen = generator((1, 1), (10, 1))
    assert (await gen.generate_groups(q, groups, reference=ref)).status == "no_evidence"
    gen.client.chat.completions.create.assert_not_awaited()


def test_compatibility_and_unbounded_callers_keep_greedy_order(monkeypatch):
    q = "A-1 B-2"
    first = [hit("A-1 " + "x" * 100)]
    groups = [first, [hit("A-1")], [hit("B-2")]]
    for strict in (True, False):
        budget = pack_context(q, [first], strict=strict).input_bytes
        monkeypatch.setattr(settings, "context_max_bytes", budget)
        candidate = groups + [[hit(str(i))] for i in range(6)] if strict else groups
        assert pack_context(q, candidate, strict=strict).chunks == tuple(first)


def test_repacking_matches_exhaustive_wire_size_oracle(monkeypatch):
    from itertools import product

    from rag.generate.citations import EvidenceIndex
    from rag.generate.prompt import build_prompt

    q = "A-1 B-2 C-3"
    groups = [
        [hit(t)]
        for t in [
            "噪声" * 30,
            "A-1",
            "C-3",
            "B-2",
            "A-1 B-2",
            "B-2 C-3",
            "补充",
            "A-1 B-2 C-3",
        ]
    ]
    candidates = []
    for flags in product((True, False), repeat=8):
        chunks = tuple(g[0] for g, keep in zip(groups, flags, strict=True) if keep)
        index = EvidenceIndex(chunks)
        if index.covers(("A-1", "B-2", "C-3")):
            size = sum(len(m["content"].encode()) for m in build_prompt(q, index))
            candidates.append((size, chunks))
    rescued = 0
    for limit in sorted({size for size, _ in candidates}):
        monkeypatch.setattr(settings, "context_max_bytes", limit)
        expected = next(chunks for size, chunks in candidates if size <= limit)
        monkeypatch.setattr(settings, "context_repack_targets", False)
        baseline = pack_context(q, groups)
        monkeypatch.setattr(settings, "context_repack_targets", True)
        selected = pack_context(q, groups)
        assert selected.chunks == expected
        if baseline.index.covers(("A-1", "B-2", "C-3")):
            assert selected.messages == baseline.messages
        else:
            rescued += 1
    assert rescued > 0


async def test_disabled_repacking_retains_safe_refusal(monkeypatch):
    q = "A-1 B-2"
    first = [hit("A-1 " + "x" * 100)]
    groups = [first, [hit("A-1")], [hit("B-2")]]
    monkeypatch.setattr(
        settings, "context_max_bytes", pack_context(q, [first]).input_bytes
    )
    monkeypatch.setattr(settings, "context_repack_targets", False)
    gen = generator((1, 1), (2, 1))
    assert (await gen.generate_groups(q, groups)).status == "no_evidence"
    gen.client.chat.completions.create.assert_not_awaited()


async def test_selected_parents_expand_once_in_source_order_only_after_validation():
    groups = [
        [hit("未选资料。")],
        [hit("AX-01 允许报销。\r\n  保存原件。"), hit("试用期除外。[99]")],
        [hit("另一个条件。"), hit("BX-02 不适用。")],
    ]
    answer = await generator((5, 1), (2, 1), (2, 2), (5, 1)).generate_groups(
        "比较 AX-01 和 BX-02", groups
    )
    assert [c.n for c in answer.citations] == [4, 5, 2, 3]
    assert [c.quote for c in answer.citations] == [
        h.content for h in groups[2] + groups[1]
    ]
    assert "未选" not in answer.text
    for c in answer.citations:
        assert answer.text[slice(*c.answer_range)] == f"[{c.n}]"
        assert c.chunk_range == (0, len(c.quote))
    # Automatically displayed siblings cannot satisfy missing model selections.
    invalid = await generator((4, 1), (2, 1)).generate_groups(
        "比较 AX-01 和 BX-02", groups
    )
    assert invalid.status == "invalid_evidence" and not invalid.citations
