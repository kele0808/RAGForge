from __future__ import annotations

from contextlib import nullcontext
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from rag.config import Settings, settings
from rag.domain import ChunkHit
from rag.providers.embeddings import InvalidEmbeddingError
from rag.retrieve.acl import visible_clause
from rag.retrieve.planning import Route
from rag.retrieve.scanning import filtered_neighbors, scan_budget
from rag.store.models import Chunk, Document


class QueryEncoder(Protocol):
    async def embed_text(self, texts: list[str]) -> list[list[float]]: ...


class VectorSearcher:
    def __init__(
        self,
        session: AsyncSession,
        embedder: QueryEncoder,
        *,
        stable_ties: bool = False,
        config: Settings = settings,
    ) -> None:
        self.config = config
        self.stable_ties = stable_ties
        self.scan_paths: list[str] = []
        self.session = session
        self.embedder = embedder

    async def search(self, query: str, *, user_id: str, top_k: int) -> list[ChunkHit]:
        if top_k <= 0:
            return []
        return (await self.search_many((Route(query, top_k),), user_id=user_id))[0]

    async def search_many(
        self, routes: tuple[Route, ...], *, user_id: str
    ) -> list[list[ChunkHit]]:
        """Batch paid inputs, then execute the vector scans on one session serially."""
        if any(not route.text.strip() for route in routes):
            raise ValueError("Query must not be empty")
        visibility = visible_clause(user_id, self.session)
        vectors = await self.embedder.embed_text([route.text for route in routes])
        if len(vectors) != len(routes):
            raise InvalidEmbeddingError("Expected one vector per query route")
        # A zero-norm vector has undefined cosine distance (NaN in pgvector).
        if self._adaptive and any(not any(vector) for vector in vectors):
            raise InvalidEmbeddingError("Query vector has zero norm")
        self.scan_paths.clear()
        budget = (
            scan_budget(self.session, max(route.limit for route in routes), self.config)
            if routes and self._adaptive
            else nullcontext()
        )
        results = []
        async with budget:
            for route, vector in zip(routes, vectors, strict=True):
                hits = await self._nearest(vector, visibility, route.limit)
                results.append(hits)
        return results

    @property
    def _adaptive(self) -> bool:
        return bool(self.config.vector_scan_timeout_ms and not self.stable_ties)

    async def _nearest(
        self, qvec: list[float], visibility: ColumnElement[bool], top_k: int
    ) -> list[ChunkHit]:
        distance = Chunk.embedding.cosine_distance(qvec)
        stmt = (
            select(
                Chunk.id,
                Chunk.document_id,
                Chunk.content,
                Document.source,
                Chunk.page,
                (1 - distance).label("score"),
            )
            .join(Document, Document.id == Chunk.document_id)
            .where(visibility)
            .order_by(distance)
            .limit(top_k)
        )

        # Only offline exact scans need this tie-break. Keep ANN index ordering intact.
        if self._adaptive:
            stmt = filtered_neighbors(
                qvec, visibility, top_k, self.config.vector_exact_limit
            )
        elif self.stable_ties:
            stmt = stmt.order_by(Chunk.id)
        policy = "adaptive" if self.config.vector_exact_limit else "iterative"
        self.scan_paths.append(
            policy + "_started" if self._adaptive else "default_started"
        )
        rows = (await self.session.execute(stmt)).all()

        path = "default"
        if self._adaptive:
            path = rows[0].path if rows else policy + "_empty"
        self.scan_paths[-1] = path
        return [
            ChunkHit(
                chunk_id=str(row.id),
                document_id=str(row.document_id),
                content=row.content,
                source=row.source,
                page=row.page,
                score=float(row.score),
            )
            for row in rows
        ]
