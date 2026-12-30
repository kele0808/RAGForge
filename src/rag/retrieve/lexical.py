from __future__ import annotations

from sqlalchemy import Text, cast, func, literal, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from rag.identifiers import exact_identifier
from rag.models.chunk import Chunk
from rag.models.document import Document
from rag.retrieve.acl import visible_clause
from rag.types import ChunkHit


class LexicalSearcher:
    def __init__(self, session: AsyncSession, *, stable_ties: bool = False) -> None:
        self.stable_ties = stable_ties
        self.session = session

    async def search(
        self, query: str, *, user_id: str, top_k: int = 50
    ) -> list[ChunkHit]:
        if top_k <= 0:
            return []
        if not query.strip():
            raise ValueError("Query must not be empty")

        identifier = exact_identifier(query)
        if identifier is not None:
            # A bag of lexemes can accidentally join ADX-156 and XYZ-157.
            predicate = func.public.rag_identifiers_v1(Chunk.content).op("@>")(
                cast([identifier], ARRAY(Text))
            )
            rank = literal(1.0)
        else:
            tsquery = func.plainto_tsquery("simple", query)
            predicate = Chunk.tsv.op("@@")(tsquery)
            rank = func.ts_rank_cd(Chunk.tsv, tsquery)
        stmt = (
            select(
                Chunk.id,
                Chunk.document_id,
                Chunk.content,
                Document.source,
                Chunk.page,
                rank.label("score"),
            )
            .join(Document, Document.id == Chunk.document_id)
            .where(visible_clause(user_id))
            .where(predicate)
            .order_by(rank.desc())
            .limit(top_k)
        )
        # Only offline exact scans need this tie-break. Keep ANN index ordering intact.
        if self.stable_ties or identifier is not None:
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
