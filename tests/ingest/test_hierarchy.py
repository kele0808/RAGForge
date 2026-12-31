"""Boundary and cost contracts for versioned, page-local passage planning."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from rag.config import settings
from rag.ingest.formats import DocumentTooLarge, Section
from rag.ingest.hierarchy import plan_chunks
from rag.ingest.pipeline import IngestPipeline
from rag.providers.embeddings import InvalidEmbeddingError
from rag.store.models import Document
from rag.store.repository import Repository


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    monkeypatch.setattr(settings, "semantic_chunking", False)
    monkeypatch.setattr(settings, "semantic_min_chars", 1)
    monkeypatch.setattr(settings, "semantic_max_units", 128)
    monkeypatch.setattr(settings, "semantic_max_chars", 16384)
    monkeypatch.setattr(settings, "semantic_distance", 0.35)


async def test_preserve_original_spans_without_space_between_chinese_sentences():
    encoder = AsyncMock()
    a = "甲" * 320 + "。"
    b = "乙" * 280 + "！"
    text = "  # 总则\n" + a + b + "\n## 例外\n不适用。"
    chunks = await plan_chunks([Section(text, 1), Section("末页", 3)], encoder)
    assert [c.content for c in chunks] == [
        "# 总则\n" + a,
        b,
        "## 例外\n不适用。",
        "末页",
    ]
    assert [c.parent_index for c in chunks] == [0, 0, 1, 2]
    for c in chunks:
        original = text if c.page == 1 else "末页"
        assert original[c.start : c.start + len(c.content)] == c.content
        assert c.version == "structure-v1"
    encoder.embed_text.assert_not_awaited()


async def test_long_lines_parent_and_admission_limits():
    encoder = AsyncMock()
    chunks = await plan_chunks([Section("a" * 2401)], encoder)
    assert [len(c.content) for c in chunks] == [800, 800, 800, 1]
    assert [c.parent_index for c in chunks] == [0, 0, 0, 1]
    with pytest.raises(DocumentTooLarge):
        await plan_chunks([Section("# title\n" * 513)], encoder)
    encoder.embed_text.assert_not_called()


async def test_semantic_break_respects_structure_and_extra_cost(monkeypatch):
    encoder = AsyncMock()
    encoder.embed_text.return_value = [[1, 0], [1, 0], [0, 1]]
    sections = [Section("病假。请假。费用。"), Section("单页", 2)]
    monkeypatch.setattr(settings, "semantic_chunking", True)
    chunks = await plan_chunks(sections, encoder)
    assert [c.content for c in chunks] == ["病假。请假。", "费用。", "单页"]
    assert [c.parent_index for c in chunks] == [0, 1, 2]
    assert chunks[0].version == "semantic-v1"
    encoder.embed_text.assert_awaited_once_with(["病假。", "请假。", "费用。"])
    for text in ["句。" * 129, ("长" * 399 + "。") * 42]:
        chunks = await plan_chunks([Section(text)], encoder)
        assert {c.version for c in chunks} == {"structure-v1"}
    assert encoder.embed_text.await_count == 1


async def test_version_persists_and_replay_skips_all_embeddings(
    db_session, monkeypatch
):
    monkeypatch.setattr(settings, "semantic_chunking", True)
    encoder = AsyncMock()
    encoder.embed_text.side_effect = [[[1, 0], [0, 1]], [[1.0] * 1536] * 2]
    repo = Repository(db_session)
    pipeline = IngestPipeline(repo, encoder)
    args = {
        "raw": "请假。差旅。".encode(),
        "owner_id": "a",
        "source": "x.md",
        "key": "k",
    }
    first = await pipeline.ingest_upload(**args)
    monkeypatch.setattr(settings, "semantic_chunking", False)
    assert await pipeline.ingest_upload(**args) == first
    assert encoder.embed_text.await_count == 2
    rows = await repo.get_chunks_by_document(first.document_id)
    assert [(c.parent_index, c.section_start, c.split_version) for c in rows] == [
        (0, 0, "semantic-v1"),
        (1, 3, "semantic-v1"),
    ]


async def test_bad_semantic_vectors_abort_before_indexing(db_session, monkeypatch):
    monkeypatch.setattr(settings, "semantic_chunking", True)
    encoder = AsyncMock()
    encoder.embed_text.return_value = [[0, 0], [0, 1]]
    pipeline = IngestPipeline(Repository(db_session), encoder)
    with pytest.raises(InvalidEmbeddingError):
        await pipeline.ingest_upload(
            "甲。乙。".encode(), owner_id="a", source="x.md", key="k"
        )
    assert encoder.embed_text.await_count == 1
    assert await db_session.scalar(select(func.count()).select_from(Document)) == 0


async def test_semantic_worst_case_cannot_pay_then_overflow(monkeypatch):
    monkeypatch.setattr(settings, "semantic_chunking", True)
    encoder = AsyncMock()
    encoder.embed_text.return_value = [[1, 0], [0, 1]]
    chunks = await plan_chunks([Section("# foo\n" * 511 + "# last\nend。")], encoder)
    assert len(chunks) == 512 and chunks[-1].version == "structure-v1"
    encoder.embed_text.assert_not_called()


async def test_fenced_heading_is_not_a_parent_boundary():
    text = "说明\n~~~python\n# comment\n~~~\n#\n下一段"
    chunks = await plan_chunks([Section(text)], AsyncMock())
    assert [c.content for c in chunks] == [
        "说明\n~~~python\n# comment\n~~~",
        "#\n下一段",
    ]


async def test_short_groups_skip_semantic_work_and_small_tails_stay_attached(
    monkeypatch,
):
    monkeypatch.setattr(settings, "semantic_chunking", True)
    encoder = AsyncMock()
    encoder.embed_text.return_value = [[1, 0], [0, 1], [1, 0]]
    monkeypatch.setattr(settings, "semantic_min_chars", 200)
    short = Section("小。段。落。")
    chunks = await plan_chunks([short], encoder)
    assert len(chunks) == 1
    encoder.embed_text.assert_not_called()
    sentence = "文" * 199 + "。"
    chunks = await plan_chunks([Section(sentence + sentence + "尾。")], encoder)
    assert [p.content for p in chunks] == [sentence, sentence + "尾。"]


@pytest.mark.parametrize("token", ["ADX-1570", "ADX-157.1", "ALT-ADX-157", "ADX-157B"])
async def test_hard_limit_cannot_invent_shorter_ticket(token):
    from rag.domain.identifiers import identifiers

    for cut in range(1, len(token)):
        text = "文" * (800 - cut) + token + "正文"
        pieces = await plan_chunks([Section(text)], AsyncMock())
        assert "".join(p.content for p in pieces) == text
        assert max(len(p.content) for p in pieces) <= 800
        assert tuple(
            code for p in pieces for code in identifiers(p.content)
        ) == identifiers(text)
