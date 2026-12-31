"""Immutable inputs and results shared by search and answer generation."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ChunkHit:
    chunk_id: str
    document_id: str
    content: str
    source: str
    page: int | None
    score: float  # Scores are comparable only within the same ranking stage.


@dataclass(frozen=True)
class RetrieveRequest:
    user_id: str
    query: str
    top_k: int = 8
    reference: str = ""
