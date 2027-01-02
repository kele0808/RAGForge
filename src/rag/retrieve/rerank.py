"""Score authorized RRF candidates without changing their provenance."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import replace
from threading import Lock
from typing import TYPE_CHECKING

from rag.config import settings
from rag.domain import ChunkHit

if TYPE_CHECKING:
    from sentence_transformers import CrossEncoder


class Reranker(ABC):
    def rerank(self, query: str, hits: list[ChunkHit]) -> list[ChunkHit]:
        """Keep RRF order for ties and RRF scores when ranking is unnecessary."""
        if len(hits) < 2:
            return hits.copy()

        scores = self._score(query, [hit.content for hit in hits])
        ranked = []
        for hit, score in zip(hits, scores, strict=True):
            if not math.isfinite(score):
                raise ValueError("Expected a finite reranker score")
            ranked.append(replace(hit, score=float(score)))
        return sorted(ranked, key=lambda hit: hit.score, reverse=True)

    @abstractmethod
    def _score(self, query: str, contents: list[str]) -> list[float]:
        """Return one score per passage in input order."""


class FakeReranker(Reranker):
    """Deterministic substring scoring for offline tests."""

    def _score(self, query: str, contents: list[str]) -> list[float]:
        return [float(query in content) for content in contents]


class CrossEncoderReranker(Reranker):
    """Load optional model weights once, on the first non-trivial request."""

    def __init__(self, model_name: str) -> None:
        self._model_name = model_name
        self._model: CrossEncoder | None = None
        self._load_lock = Lock()

    def _score(self, query: str, contents: list[str]) -> list[float]:
        # Concurrent cold requests must not allocate two copies of the weights.
        with self._load_lock:
            if self._model is None:
                from sentence_transformers import CrossEncoder

                self._model = CrossEncoder(self._model_name)
        # This backend scores only (query, full text). Reuse computation, never
        # the source, metadata, or neighboring context of another passage.
        inputs = (
            list(dict.fromkeys(contents))
            if settings.rerank_reuse_exact_scores
            else contents
        )
        scores = [
            float(score) for score in self._model.predict([(query, c) for c in inputs])
        ]
        if len(inputs) == len(contents):
            return scores
        by_text = dict(zip(inputs, scores, strict=True))
        return [by_text[content] for content in contents]
