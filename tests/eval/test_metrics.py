"""Small hand-calculated examples independent of any model or database."""

import pytest

from rag.eval.metrics import aggregate, hit_at_k, recall_at_k, reciprocal_rank, score


def test_partial_evidence_and_duplicate_hits():
    expected = {"a", "b"}
    ranking = ["x", "a", "a", "b"]
    assert hit_at_k(expected, ranking, 1) == 0
    assert hit_at_k(expected, ranking, 3) == 1
    assert recall_at_k(expected, ranking, 3) == 0.5
    assert recall_at_k(expected, ranking, 4) == 1
    assert reciprocal_rank(expected, ranking, 3) == 0.5
    assert reciprocal_rank(expected, ranking, 1) == 0


def test_macro_average_includes_misses_and_stops_at_ten():
    results = aggregate(
        [
            score({"a", "b"}, ["a", "x", "y", "z", "v", "b"]),
            score({"c"}, ["x"] * 10 + ["c"]),
            score({"d"}, []),
        ]
    )
    assert results == pytest.approx(
        {
            "hit_at_1": 1 / 3,
            "hit_at_5": 1 / 3,
            "hit_at_10": 1 / 3,
            "recall_at_1": 1 / 6,
            "recall_at_5": 1 / 6,
            "recall_at_10": 1 / 3,
            "mrr_at_10": 1 / 3,
        }
    )


def test_no_empty_denominators_or_invalid_cutoffs():
    with pytest.raises(ValueError):
        aggregate([])
    with pytest.raises(ValueError):
        score(set(), [])
    with pytest.raises(ValueError):
        reciprocal_rank({"x"}, ["x"], 0)
