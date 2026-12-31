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
