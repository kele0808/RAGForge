"""Compare authorized strict-answer replays against independent human labels."""

import json
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from rag.eval.dataset import EvaluationInputError

Key = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9._-]{1,128}$")]


def _unique(values: list[str]) -> list[str]:
    if len(values) != len(set(values)):
        raise ValueError("Duplicate evidence")
    return values


Evidence = Annotated[list[Key], AfterValidator(_unique)]


class _Case(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    case_id: Key
    scope: Key


class _Label(_Case):
    alternatives: list[Annotated[Evidence, Field(min_length=1)]]

    def complete(self, observed: list[str]) -> bool:
        # A union across alternative justifications is not a justification.
        present = set(observed)
        return any(present.issuperset(group) for group in self.alternatives)


class _Replay(_Case):
    expanded: Evidence
    packed: Evidence
    cited: Evidence
    status: Literal["extracted", "no_evidence", "invalid_evidence"]

    @model_validator(mode="after")
    def check_chain(self):
        if not set(self.cited) <= set(self.packed) <= set(self.expanded):
            raise ValueError("Non-nested evidence")
        if bool(self.cited) != (self.status == "extracted"):
            raise ValueError("Inconsistent answer")
        return self


def _object(fields):
    record = dict(fields)
    if len(record) != len(fields):
        raise ValueError("Duplicate field")
    return record


def _read[T: _Case](path: Path, schema: type[T]) -> tuple[dict[str, T], str]:
    digest = sha256()
    rows = {}
    try:
        with path.open("rb") as stream:
            for line in stream:
                digest.update(line)
                raw = json.loads(line.decode("utf-8"), object_pairs_hook=_object)
                item = schema.model_validate(raw)
                if item.case_id in rows:
                    raise ValueError("Duplicate case")
                rows[item.case_id] = item
        if not rows:
            raise ValueError("Empty evaluation")
    except (ValueError, OSError, RecursionError):
        raise EvaluationInputError("Invalid evaluation input") from None
    return rows, digest.hexdigest()


def _score(labels: dict[str, _Label], runs: dict[str, _Replay]):
    if labels.keys() != runs.keys():
        raise EvaluationInputError("Invalid evaluation input")
    passed = set()
    counts = {
        "expanded_complete": 0,
        "packed_complete": 0,
        "cited_complete": 0,
        "correct_refusals": 0,
        "false_refusals": 0,
        "false_answers": 0,
        "partial_answers": 0,
        "invalid": 0,
    }
    positives = 0
    for key, label in labels.items():
        run = runs[key]
        if run.scope != label.scope:
            raise EvaluationInputError("Invalid evaluation input")
        counts["invalid"] += run.status == "invalid_evidence"
        if label.alternatives:
            positives += 1
            counts["expanded_complete"] += label.complete(run.expanded)
            counts["packed_complete"] += label.complete(run.packed)
            complete = label.complete(run.cited)
            counts["cited_complete"] += complete
            counts["false_refusals"] += run.status == "no_evidence"
            counts["partial_answers"] += bool(run.cited) and not complete
        else:
            complete = run.status == "no_evidence"
            counts["correct_refusals"] += complete
            counts["false_answers"] += run.status == "extracted"
        if complete:
            passed.add(key)
    negatives = len(labels) - positives
    return {
        **counts,
        "answerable": positives,
        "unanswerable": negatives,
        "complete_rate": counts["cited_complete"] / positives if positives else None,
        "false_refusal_rate": counts["false_refusals"] / positives
        if positives
        else None,
        "false_answer_rate": counts["false_answers"] / negatives if negatives else None,
    }, passed


def compare(gold: Path, baseline: Path, candidate: Path) -> dict:
    """Only aggregate values and exact file fingerprints leave this function."""
    labels, gold_hash = _read(gold, _Label)
    previous, before_hash = _read(baseline, _Replay)
    current, after_hash = _read(candidate, _Replay)
    before, old = _score(labels, previous)
    after, new = _score(labels, current)
    return {
        "sha256": {"gold": gold_hash, "baseline": before_hash, "candidate": after_hash},
        "baseline": before,
        "candidate": after,
        "gained": len(new - old),
        "lost": len(old - new),
        "net": len(new) - len(old),
    }
