import json
from dataclasses import asdict

import pytest

from rag.domain import ChunkHit
from rag.generate.citations import (
    EvidenceIndex,
    bind_citations,
    compatible_answer,
    parse_citation_numbers,
)

FIRST = ChunkHit(
    "first",
    "doc",
    "引言。" + "长" * 210 + "。\n 📝无需证明。  📝无需证明。",
    "a.md",
    4,
    0.9,
)
SECOND = ChunkHit(
    "second", "other", "原文[99]。条件A，条件B；均适用。", "b.md", None, 0.7
)


def payload(*pairs):
    return json.dumps({"selections": [{"n": n, "unit": unit} for n, unit in pairs]})


def test_snapshot_round_trip_repeats_and_original_markers():
    hits = [FIRST, SECOND]
    index = EvidenceIndex(hits)
    hits.reverse()
    answer = index.resolve(payload((2, 1), (1, 4), (2, 1), (2, 2)))
    assert answer.status == "extracted"
    assert answer.text == f"{SECOND.content}[2]\n{FIRST.content}[1]"
    assert [cite.n for cite in answer.citations] == [2, 1]
    for cite in answer.citations:
        hit = [FIRST, SECOND][cite.n - 1]
        assert hit.content[slice(*cite.chunk_range)] == cite.quote
        assert answer.text[slice(*cite.answer_range)] == f"[{cite.n}]"
        assert (cite.chunk_id, cite.document_id, cite.source, cite.page) == (
            hit.chunk_id,
            hit.document_id,
            hit.source,
            hit.page,
        )
        assert cite.char_range is None
    assert answer.citations[1].chunk_range == (0, len(FIRST.content))
    assert json.loads(json.dumps(asdict(answer)))["status"] == "extracted"


@pytest.mark.parametrize(
    "bad",
    [
        payload((1, 1), (2, 1)),
        payload((1, 0)),
        payload((-1, 1)),
        payload((1, 5)),
        payload((True, 1)),
        payload(("1", 1)),
        payload((1, 1.0)),
        payload(*[(1, 1)] * 17),
        '{"selections":[{"n":1,"unit":3,"quote":"需证明。"}]}',
        '{"selections":[{"n":99,"n":1,"unit":1}]}',
        '{"selections":[],"text":"secret"}',
        "null",
        "[]",
        "根据[1]",
        "{",
        " " * 16384 + payload((1, 1)),
        "[" * 1100 + "]" * 1100,
    ],
)
def test_invalid_selection_rejects_whole_answer(bad):
    answer = EvidenceIndex([FIRST]).resolve(bad)
    assert answer.status == "invalid_evidence"
    assert answer.citations == []
    assert answer.text == "无法核验引用，暂不能回答。"


def test_abstention_and_blank_chunks_keep_original_numbers():
    blank = ChunkHit("blank", "d", " \n", "a", None, 0)
    index = EvidenceIndex([blank, FIRST])
    assert index.resolve(payload()).status == "no_evidence"
    assert index.resolve(payload((1, 1))).status == "invalid_evidence"
    assert index.resolve(payload((2, 3))).text == f"{FIRST.content}[2]"


def test_compatible_markers_are_bounded_and_ordered():
    text = "根据[2][0][1][2][99][01][-1][３][" + "9" * 5000 + "]"
    assert parse_citation_numbers(text) == [2, 1, 99]
    hits = [FIRST, SECOND]
    assert [c.chunk_id for c in bind_citations(text, hits)] == ["second", "first"]
    answer = compatible_answer(text, hits)
    assert answer.status == "unverified"
    assert answer.text == "根据[2][1][2]"
    assert answer.citations[1].quote == FIRST.content[:200]
    for cite in answer.citations:
        assert answer.text[slice(*cite.answer_range)] == f"[{cite.n}]"


def test_cleaning_must_not_fabricate_new_references():
    result = compatible_answer("原文[1[99]]", [FIRST])
    assert not result.citations
    assert "[1]" not in result.text


@pytest.mark.parametrize("field", ["document_id", "source", "page"])
def test_explicit_parent_must_share_document_and_page(field):
    from dataclasses import replace

    other = replace(FIRST, **{field: getattr(SECOND, field)})
    with pytest.raises(ValueError, match="Inconsistent"):
        EvidenceIndex.from_groups([[FIRST, other]])


def test_selection_limit_never_truncates_a_selected_parent():
    from dataclasses import replace

    group = [replace(FIRST, chunk_id=str(i), content=f"条款{i}。") for i in range(18)]
    index = EvidenceIndex.from_groups([group])
    group.clear()
    answer = index.resolve(payload((1, 1)))
    assert len(answer.citations) == 18
    assert answer.text.endswith("条款17。[18]")
