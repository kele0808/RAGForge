from __future__ import annotations

from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from rag.ingest.embedder import InvalidEmbeddingError
from rag.models.chunk import Chunk
from rag.models.document import Document
from rag.retrieve.acl import visible_clause
from rag.retrieve.planning import Route
from rag.types import ChunkHit


class QueryEncoder(Protocol):
    async def embed_text(self, texts: list[str]) -> list[list[float]]: ...


class VectorSearcher:
    def __init__(
        self,
        session: AsyncSession,
        embedder: QueryEncoder,
        *,
        stable_ties: bool = False,
    ) -> None:
        self.stable_ties = stable_ties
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
        return [
            await self._nearest(vector, visibility, route.limit)
            for route, vector in zip(routes, vectors, strict=True)
        ]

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
        if self.stable_ties:
            stmt = stmt.order_by(Chunk.id)
        rows = (await self.session.execute(stmt)).all()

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
