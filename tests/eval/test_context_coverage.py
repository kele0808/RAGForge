"""Coverage requires the correct source interval, not a matching answer string."""

from rag.domain import ChunkHit
from rag.eval.context_coverage import Span, benchmark, covered


def test_location_and_document_must_match():
    target = Span("d", 20, 24)
    hit = ChunkHit("id", "d", "test", "x", None, 1)
    assert covered(target, [hit], {"id": 20})
    assert not covered(target, [hit], {"id": 19})
    assert not covered(Span("other", 20, 24), [hit], {"id": 20})
    assert not covered(target, [], {"id": 20})


async def test_parent_can_restore_absent_span_on_same_snapshot(db_session, monkeypatch):
    from rag.config import settings

    monkeypatch.setattr(settings, "semantic_chunking", False)
    text = "关键字。" * 100 + "范围。" * 80
    result = await benchmark(
        db_session, [text], [("关键字", Span("0", 400, 402))], top_k=1
    )
    assert result["child_hits"] == 0 and result["parent_hits"] == 1
    assert result["parent_mean_bytes"] > result["child_mean_bytes"]
