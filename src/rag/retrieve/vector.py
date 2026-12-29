from __future__ import annotations

from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rag.models.chunk import Chunk
from rag.models.document import Document
from rag.retrieve.acl import visible_clause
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
        if not query.strip():
            raise ValueError("Query must not be empty")
        visibility = visible_clause(user_id)
        vectors = await self.embedder.embed_text([query])
        qvec = vectors[0]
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
