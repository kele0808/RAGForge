"""Append one validated aggregate per successful evaluation on Linux."""

import csv
import fcntl
import io
from pathlib import Path

from rag.eval.dataset import EvaluationInputError

FIELDS = (
    "timestamp",
    "git_sha",
    "dataset_sha256",
    "embedding_model",
    "rerank_model",
    "rerank_candidates",
    "han_bigram_enabled",
    "recall_k",
    "top_k",
    "n_questions",
    "n_passages",
    "hit_at_1",
    "hit_at_5",
    "hit_at_10",
    "recall_at_1",
    "recall_at_5",
    "recall_at_10",
    "mrr_at_10",
    "fallback_count",
)


def _validate(existing: str) -> None:
    if existing:
        rows = csv.reader(io.StringIO(existing), strict=True)
        header = next(rows)
        if header == [key for key in FIELDS if key != "han_bigram_enabled"]:
            raise EvaluationInputError(
                "Report predates Han bigram tracking. Choose a new --out path"
            )
        if (
            not existing.endswith("\n")
            or header != list(FIELDS)
            or any(len(r) != len(FIELDS) for r in rows)
        ):
            raise EvaluationInputError("Incompatible or incomplete evaluation report")


def check_report(path: Path) -> None:
    """Reject incompatible reports before any paid requests. Recheck under the write lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        with path.open(encoding="utf-8", newline="") as stream:
            fcntl.flock(stream, fcntl.LOCK_SH)
            _validate(stream.read())


def append_report(path: Path, row: dict) -> None:
    if any(
        isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@"))
        for value in row.values()
    ):
        raise EvaluationInputError("Unsafe spreadsheet field")
    if row.keys() != set(FIELDS):
        raise ValueError("Unexpected report fields")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8", newline="") as stream:
        # Lock across header validation and write so concurrent runs share one header.
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.seek(0)
        existing = stream.read()
        _validate(existing)
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
        if not existing:
            writer.writeheader()
        writer.writerow(row)
