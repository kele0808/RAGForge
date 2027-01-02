import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rag.domain import ChunkHit
from rag.retrieve.rerank import CrossEncoderReranker, FakeReranker

MENU = ChunkHit("1", "a", "食堂菜单", "a.md", None, 0.99)
LEAVE = ChunkHit("2", "b", "病假需要医院证明", "b.md", 2, 0.10)


def test_fake_replaces_scores_and_preserves_ties():
    hits = [MENU, LEAVE, replace(MENU, chunk_id="3")]
    assert FakeReranker().rerank("医院证明", hits) == [
        replace(LEAVE, score=1.0),
        replace(MENU, score=0.0),
        replace(hits[2], score=0.0),
    ]
    assert hits[0].score == 0.99


@pytest.mark.parametrize("hits", [[], [MENU]])
def test_skip_before_optional_import(monkeypatch, hits):
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    out = CrossEncoderReranker("unused").rerank("q", hits)
    assert out == hits and out is not hits


def test_model_receives_query_first_and_is_reused(monkeypatch):
    factory = Mock()
    factory.return_value.predict.return_value = [-1.0, 0.4]
    monkeypatch.setitem(
        sys.modules, "sentence_transformers", SimpleNamespace(CrossEncoder=factory)
    )
    ranker = CrossEncoderReranker("model")
    for _ in range(2):
        assert ranker.rerank("q", [MENU, LEAVE]) == [
            replace(LEAVE, score=0.4),
            replace(MENU, score=-1.0),
        ]
    factory.assert_called_once_with("model")
    factory.return_value.predict.assert_called_with(
        [("q", MENU.content), ("q", LEAVE.content)]
    )


@pytest.mark.parametrize(
    "scores", [[1], [1, 2, 3], [1, float("nan")], [float("inf"), 0]]
)
def test_invalid_model_scores_are_rejected(monkeypatch, scores):
    ranker = FakeReranker()
    monkeypatch.setattr(ranker, "_score", lambda query, contents: scores)
    with pytest.raises(ValueError):
        ranker.rerank("q", [MENU, LEAVE])


@pytest.mark.slow
def test_cross_encoder_reranker_real_model():
    pytest.importorskip("sentence_transformers")
    ranker = CrossEncoderReranker("BAAI/bge-reranker-base")
    assert ranker.rerank("病假需要什么证明？", [MENU, LEAVE])[0].chunk_id == "2"


def test_exact_reuse_matches_unoptimized_order_and_all_locations(monkeypatch):
    from rag.config import settings

    texts = ["AX-01 可寄", "AX-01 不可寄", "AX-02 可寄", "AX-01  可寄", "ax-01 可寄"]
    hits = [
        ChunkHit(str(i), str(i), texts[i % 5], f"{i}.md", i + 1, 0.0) for i in range(50)
    ]
    factory = Mock()
    factory.return_value.predict.side_effect = lambda pairs: [
        float(texts.index(t)) for _, t in pairs
    ]
    monkeypatch.setitem(
        sys.modules, "sentence_transformers", SimpleNamespace(CrossEncoder=factory)
    )
    ranker = CrossEncoderReranker("local")
    monkeypatch.setattr(settings, "rerank_reuse_exact_scores", False)
    baseline = ranker.rerank("q", hits)
    predict = factory.return_value.predict
    assert len(predict.call_args.args[0]) == 50
    monkeypatch.setattr(settings, "rerank_reuse_exact_scores", True)
    assert ranker.rerank("q", hits) == baseline
    predict.assert_called_with([("q", t) for t in texts])
    assert ranker.rerank("q", hits) == baseline
    predict.assert_called_with([("q", t) for t in texts])
    assert predict.call_count == 3


def test_identical_passages_still_score_and_validate_count(monkeypatch):
    from rag.config import settings

    monkeypatch.setattr(settings, "rerank_reuse_exact_scores", True)
    factory = Mock()
    monkeypatch.setitem(
        sys.modules, "sentence_transformers", SimpleNamespace(CrossEncoder=factory)
    )
    ranker = CrossEncoderReranker("local")
    hits = [MENU, replace(MENU, chunk_id="3", page=2)]
    factory.return_value.predict.return_value = [-2.0]
    assert ranker.rerank("q", hits) == [replace(h, score=-2.0) for h in hits]
    factory.return_value.predict.return_value = [1.0, 2.0]
    with pytest.raises(ValueError):
        ranker.rerank("q", hits)


def test_punctuation_is_part_of_the_scoring_input(monkeypatch):
    from rag.config import settings

    monkeypatch.setattr(settings, "rerank_reuse_exact_scores", True)
    model = Mock()
    ranker = CrossEncoderReranker("local")
    monkeypatch.setattr(ranker, "_model", model)
    model.predict.return_value = [0.1, 0.9]
    hits = [replace(MENU, content="允许？"), replace(LEAVE, content="允许。")]
    assert ranker.rerank("q", hits)[0].chunk_id == LEAVE.chunk_id
    model.predict.assert_called_once_with([("q", "允许？"), ("q", "允许。")])
