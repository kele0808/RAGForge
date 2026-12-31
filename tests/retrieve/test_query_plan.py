"""Bounded branch allocation, rank fusion and model-call contracts."""

from unittest.mock import AsyncMock, Mock

import pytest

from rag.config import settings
from rag.domain import ChunkHit, RetrieveRequest
from rag.retrieve.service import RetrievalTrace, RetrieveService


def hit(key, content):
    return ChunkHit(key, "d", content, "ticket", None, 1.0)


def test_balanced_routes_preserve_literal_newlines_and_current_target():
    from rag.retrieve.planning import plan_query

    req = RetrieveRequest("a", "比较 ADX-1\n和 ADX-2", reference="旧的 X-3")
    plan = plan_query(req, 7)
    assert plan.targets == ("ADX-1", "ADX-2")
    assert plan.resolved == "旧的 X-3\n比较 ADX-1\n和 ADX-2"
    assert [(r.text, r.limit) for r in plan.lexical] == [
        ("ADX-1", 2),
        ("ADX-2", 2),
        (req.query, 2),
        (plan.resolved, 1),
    ]
    assert [(r.text, r.limit) for r in plan.vector] == [
        (req.query, 4),
        (plan.resolved, 3),
    ]
    assert len(plan_query(req, 1).lexical) == 1
    assert len(plan_query(RetrieveRequest("a", "adx-1"), 50).lexical) == 1
    assert len(plan_query(RetrieveRequest("a", "x", reference="x"), 50).vector) == 1
    many = plan_query(RetrieveRequest("a", "A-1 B-2 C-3"), 50)
    assert len(many.lexical) == 3 and len(many.targets) == 3


async def test_distractors_cannot_erase_second_target_before_or_after_rerank(
    monkeypatch,
):
    monkeypatch.setattr(settings, "rerank_candidates", 3)
    a, b, c = (
        hit("1", "工单A-1处理完毕"),
        hit("2", "B-2 已退回"),
        hit("3", "错误的B-20"),
    )
    lex = Mock(search=AsyncMock(side_effect=[[a], [b], [c], [c]]))
    vec = Mock(search=AsyncMock(side_effect=[[c, a], [c, a]]))
    ranker = Mock()
    ranker.rerank.side_effect = lambda query, items: sorted(
        items, key=lambda h: h.chunk_id == "2"
    )
    trace = RetrievalTrace()
    service = RetrieveService(lex, vec, ranker)
    req = RetrieveRequest("alice", "A-1 和 B-2", 2, reference="之前")
    hits = await service.retrieve(req, recall_k=8, trace=trace)
    assert {h.chunk_id for h in hits} == {"1", "2"}
    assert ranker.rerank.call_count == 1 and len(ranker.rerank.call_args.args[1]) == 3
    assert (trace.lexical_routes, trace.vector_routes, trace.target_count) == (4, 2, 2)
    for backend in (lex, vec):
        assert sum(c.kwargs["top_k"] for c in backend.search.await_args_list) == 8
        assert {c.kwargs["user_id"] for c in backend.search.await_args_list} == {
            "alice"
        }
    monkeypatch.setattr(settings, "rerank_candidates", 2)
    lex.search.side_effect = [[a], [b], [c], [c]]
    vec.search.side_effect = [[c, a], [c, a]]
    ranker.rerank.side_effect = TimeoutError
    assert {
        h.chunk_id for h in await service.retrieve(req, recall_k=8, trace=trace)
    } == {"1", "2"}
    assert trace.fallback_reason == "timeout"


async def test_real_vector_search_batches_both_views(db_session):
    from rag.retrieve.lexical import LexicalSearcher
    from rag.retrieve.vector import VectorSearcher

    encoder = AsyncMock()
    encoder.embed_text.return_value = [[1.0] * 1536, [2.0] * 1536]
    service = RetrieveService(
        LexicalSearcher(db_session), VectorSearcher(db_session, encoder), None
    )
    assert await service.retrieve(RetrieveRequest("a", "当前", reference="历史")) == []
    encoder.embed_text.assert_awaited_once_with(["当前", "历史\n当前"])
    encoder.embed_text.return_value = [[1.0] * 1536]
    with pytest.raises(ValueError):
        await service.retrieve(RetrieveRequest("a", "当前", reference="历史"))


async def test_additional_route_failure_propagates_before_rerank():
    lexical = Mock(search=AsyncMock(side_effect=[[], PermissionError]))
    vector = Mock(search=AsyncMock(return_value=[]))
    ranker = Mock()
    with pytest.raises(PermissionError):
        await RetrieveService(lexical, vector, ranker).retrieve(
            RetrieveRequest("a", "当前", reference="历史")
        )
    ranker.rerank.assert_not_called()


def test_small_comparison_finds_full_cover_when_greedy_would_miss():
    from rag.retrieve.planning import prioritize_targets

    hits = [hit("first", "A-1 B-2"), hit("second", "A-1 C-3"), hit("third", "B-2 D-4")]
    result = prioritize_targets(hits, ("A-1", "B-2", "C-3", "D-4"), 2)
    assert [h.chunk_id for h in result] == ["second", "third"]
