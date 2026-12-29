"""Validate local relevance labels before opening a database or calling a model."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class EvaluationInputError(ValueError):
    """Only fixed diagnostics that are safe for the CLI."""


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Question(_Record):
    question: Text
    expected_chunk_ids: list[Text] = Field(min_length=1)
    notes: str | None = None


class Passage(_Record):
    chunk_id: Text
    content: Text


@dataclass(frozen=True)
class Dataset:
    questions: list[Question]
    passages: list[Passage]
    digest: str


def _parse[T: _Record](raw: bytes, model: type[T]) -> list[T]:
    rows = []
    for index, line in enumerate(raw.splitlines(), 1):
        try:
            rows.append(model.model_validate_json(line))
        except ValidationError:
            # Pydantic includes raw values by default. They may be private.
            raise EvaluationInputError(
                f"Invalid {model.__name__} at line {index}"
            ) from None
    if not rows:
        raise EvaluationInputError(f"Missing {model.__name__} rows")
    return rows


def load_dataset(golden: Path, corpus: Path) -> Dataset:
    labels, texts = golden.read_bytes(), corpus.read_bytes()
    questions = _parse(labels, Question)
    passages = _parse(texts, Passage)
    ids = {p.chunk_id for p in passages}
    if len(ids) != len(passages) or len({q.question for q in questions}) != len(
        questions
    ):
        raise EvaluationInputError("Duplicate passage ID or question")
    for index, question in enumerate(questions, 1):
        expected = set(question.expected_chunk_ids)
        if len(expected) != len(question.expected_chunk_ids) or not expected <= ids:
            raise EvaluationInputError(
                f"Duplicate or unknown relevance label at line {index}"
            )
    digest = sha256(sha256(labels).digest() + sha256(texts).digest()).hexdigest()
    return Dataset(questions, passages, digest)
