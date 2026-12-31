from __future__ import annotations

from sqlalchemy import Text, case, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import ARRAY, TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession

from rag.config import settings
from rag.identifiers import exact_identifier
from rag.models.chunk import Chunk
from rag.models.document import Document
from rag.retrieve.acl import visible_clause
from rag.retrieve.chinese import han_bigrams as query_pairs
from rag.types import ChunkHit


class LexicalSearcher:
    def __init__(
        self,
        session: AsyncSession,
        *,
        stable_ties: bool = False,
        han_bigrams: bool | None = None,
    ) -> None:
        self.stable_ties = stable_ties
        self.session = session
        self.han_bigrams = (
            settings.han_bigram_enabled if han_bigrams is None else han_bigrams
        )

    async def search(
        self, query: str, *, user_id: str, top_k: int = 50
    ) -> list[ChunkHit]:
        if top_k <= 0:
            return []
        if not query.strip():
            raise ValueError("Query must not be empty")

        identifier = exact_identifier(query)
        pairs = query_pairs(query) if self.han_bigrams and identifier is None else ()
        if identifier is not None:
            # A bag of lexemes can accidentally join ADX-156 and XYZ-157.
            predicate = func.public.rag_identifiers_v1(Chunk.content).op("@>")(
                cast([identifier], ARRAY(Text))
            )
            rank = literal(1.0)
        else:
            tsquery = func.plainto_tsquery("simple", query)
            predicate = Chunk.tsv.op("@@")(tsquery)
            if pairs:
                # Bind only Han pairs and fixed OR operators. Direct tsquery
                # input avoids passing the pairs through a locale-specific parser.
                terms = cast(" | ".join(pairs), TSQUERY)
                vector = func.public.rag_han_bigrams_v1(Chunk.content)
                # Score at most 32 distinct substrings per match. Rebuilding
                # the full document tsvector here dominates common-term queries.
                pair = func.unnest(cast(list(pairs), ARRAY(Text))).column_valued("pair")
                matches = (
                    select(func.count())
                    .where(func.strpos(Chunk.content, pair) > 0)
                    .correlate(Chunk)
                    .scalar_subquery()
                )
                rank = case((predicate, 2.0), else_=0.0) + matches / float(len(pairs))
                predicate = or_(predicate, vector.op("@@")(terms))
            else:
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
            .where(visible_clause(user_id, self.session))
            .where(predicate)
            .order_by(rank.desc())
            .limit(top_k)
        )
        # Equal term coverage is common. Stabilize ties before applying LIMIT.
        if self.stable_ties or identifier is not None or pairs:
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
