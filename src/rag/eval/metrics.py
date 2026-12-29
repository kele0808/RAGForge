"""Binary relevance metrics. Every question has equal weight, including misses."""

from statistics import fmean

CUTOFFS = (1, 5, 10)


def _prefix(expected: set[str], retrieved: list[str], k: int) -> list[str]:
    if not expected or k < 1:
        raise ValueError("Expected nonempty relevance labels and a positive cutoff")
    return retrieved[:k]


def hit_at_k(expected: set[str], retrieved: list[str], k: int) -> int:
    return int(not expected.isdisjoint(_prefix(expected, retrieved, k)))


def recall_at_k(expected: set[str], retrieved: list[str], k: int) -> float:
    """A duplicate result consumes a rank but cannot earn credit twice."""
    return len(expected.intersection(_prefix(expected, retrieved, k))) / len(expected)


def reciprocal_rank(expected: set[str], retrieved: list[str], k: int) -> float:
    for rank, item in enumerate(_prefix(expected, retrieved, k), 1):
        if item in expected:
            return 1 / rank
    return 0.0


def score(expected: set[str], retrieved: list[str]) -> dict[str, float]:
    row = {}
    for k in CUTOFFS:
        row[f"hit_at_{k}"] = hit_at_k(expected, retrieved, k)
        row[f"recall_at_{k}"] = recall_at_k(expected, retrieved, k)
    row["mrr_at_10"] = reciprocal_rank(expected, retrieved, 10)
    return row


def aggregate(rows: list[dict[str, float]]) -> dict[str, float]:
    if not rows:
        raise ValueError("No questions to evaluate")
    return {name: fmean(row[name] for row in rows) for name in rows[0]}
