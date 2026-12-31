"""Answer states and verifiable citations shared across interfaces."""

from dataclasses import dataclass
from enum import StrEnum


class AnswerStatus(StrEnum):
    EXTRACTED = "extracted"
    UNVERIFIED = "unverified"
    NO_EVIDENCE = "no_evidence"
    NEEDS_CLARIFICATION = "needs_clarification"
    INVALID_EVIDENCE = "invalid_evidence"


@dataclass(frozen=True)
class Citation:
    """Half-open Unicode offsets. Only answer_range denotes a trusted link."""

    n: int
    chunk_id: str
    document_id: str
    source: str
    page: int | None
    quote: str
    char_range: tuple[int, int] | None = None  # Reserved for original file offsets.
    chunk_range: tuple[int, int] | None = None
    answer_range: tuple[int, int] | None = None


@dataclass(frozen=True)
class Answer:
    text: str
    citations: list[Citation]
    status: AnswerStatus
