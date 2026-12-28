from __future__ import annotations

from dataclasses import dataclass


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
