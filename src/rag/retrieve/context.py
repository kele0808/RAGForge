"""Read authorized parent groups using only ranked IDs from the retrieval snapshot."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from rag.models.chunk import Chunk
from rag.models.document import Document
from rag.retrieve.acl import visible_clause
from rag.types import ChunkHit


class ContextReader:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def expand(
        self, hits: list[ChunkHit], *, user_id: str
    ) -> list[list[ChunkHit]]:
        """One statement rechecks visibility and reads all siblings in source order."""
        visibility = visible_clause(user_id)
        if not hits:
            return []
        seed = aliased(Chunk)
        siblings = and_(
            seed.parent_index == Chunk.parent_index,
            seed.split_version == Chunk.split_version,
            seed.page.is_not_distinct_from(Chunk.page),
        )
        # SQL equality on NULL parent/version never groups legacy rows.
        statement = (
            select(
                seed.id.label("seed_id"),
                Chunk.id,
                Chunk.document_id,
                Chunk.content,
                Document.source,
                Chunk.page,
            )
            .select_from(seed)
            .join(Document, Document.id == seed.document_id)
            .join(
                Chunk,
                and_(
                    Chunk.document_id == seed.document_id,
                    or_(Chunk.id == seed.id, siblings),
                ),
            )
            .where(visibility, seed.id.in_([UUID(hit.chunk_id) for hit in hits]))
            .order_by(Chunk.chunk_index, Chunk.id)
        )
        by_seed = defaultdict(list)
        for row in await self.session.execute(statement):
            by_seed[str(row.seed_id)].append(row)

        groups = []
        seen = set()
        for hit in hits:
            if hit.chunk_id in seen or not (rows := by_seed.get(hit.chunk_id)):
                continue
            # This is group priority, not a reranker score for unseen siblings.
            group = [
                ChunkHit(
                    str(r.id),
                    str(r.document_id),
                    r.content,
                    r.source,
                    r.page,
                    hit.score,
                )
                for r in rows
            ]
            seen.update(child.chunk_id for child in group)
            groups.append(group)
        return groups
