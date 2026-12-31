"""Boundary ties receive only the slots left after strictly nearer rows."""

from rag.eval.filtered_neighbors import overlap


def test_ties_do_not_compensate_for_missing_closer_rows():
    exact = {"a": 1.0, "b": 0.5, "c": 0.5}
    assert overlap(exact, {"b": 0.5, "c": 0.5, "d": 0.5}) == 2 / 3
    assert overlap(exact, {"a": 1.0, "d": 0.5, "e": 0.5}) == 1
    assert overlap(exact, {}) == 0
    assert overlap({}, {}) is None
