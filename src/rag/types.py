from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


@dataclass(frozen=True)
class ChunkHit:
    chunk_id: str
    document_id: str
    content: str
    source: str
    page: int | None
    score: float  # 当前阶段的排序分数，仅同阶段可比较


@dataclass(frozen=True)
class RetrieveRequest:
    user_id: str
    query: str
    top_k: int = 8
    reference: str = ""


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
