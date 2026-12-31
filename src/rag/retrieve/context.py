"""Read authorized parent groups using only ranked IDs from the retrieval snapshot."""

from collections import defaultdict
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from rag.identifiers import has_broken_identifier
from rag.models.chunk import Chunk
from rag.models.document import Document
from rag.retrieve.acl import visible_clause
from rag.types import ChunkHit


def _adjacent_edge(direction: int):
    """Read minimal context at possible legacy hard cuts, never another document."""
    neighbor = aliased(Chunk)
    left, right = (neighbor, Chunk) if direction < 0 else (Chunk, neighbor)
    adjacent = or_(
        left.section_start + func.length(left.content) == right.section_start,
        and_(left.section_start.is_(None), func.length(left.content) == 800),
    )
    edge = (
        func.right(neighbor.content, 1)
        if direction < 0
        else func.left(neighbor.content, 2)
    )
    return (
        # Empty string means no adjacent edge. NULL means competing rows,
        # which cannot safely establish the original token boundary.
        select(case((func.count() > 1, None), else_=func.coalesce(func.min(edge), "")))
        .where(
            neighbor.document_id == Chunk.document_id,
            neighbor.chunk_index == Chunk.chunk_index + direction,
            neighbor.page.is_not_distinct_from(Chunk.page),
            adjacent,
        )
        .correlate(Chunk)
        .scalar_subquery()
    )


class ContextReader:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def matches_snapshot(self, hits: Sequence[ChunkHit], *, user_id: str) -> bool:
        """Check all disclosed fields against a fresh READ COMMITTED statement."""
        visibility = visible_clause(user_id, self.session)
        if not hits:
            return True
        # Select scalar columns so the identity map cannot return stale objects.
        statement = (
            select(
                Chunk.id, Chunk.document_id, Chunk.content, Document.source, Chunk.page
            )
            .join(Document, Document.id == Chunk.document_id)
            .where(visibility, Chunk.id.in_({UUID(hit.chunk_id) for hit in hits}))
        )
        current = {
            str(row.id): (str(row.document_id), row.content, row.source, row.page)
            for row in await self.session.execute(statement)
        }
        return all(
            current.get(hit.chunk_id)
            == (hit.document_id, hit.content, hit.source, hit.page)
            for hit in hits
        )

    async def expand(
        self, hits: list[ChunkHit], *, user_id: str, verify_identifiers: bool = False
    ) -> list[list[ChunkHit]]:
        """One statement rechecks visibility and reads all siblings in source order."""
        visibility = visible_clause(user_id, self.session)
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
        if verify_identifiers:
            statement = statement.add_columns(
                _adjacent_edge(-1).label("before"),
                _adjacent_edge(1).label("after"),
            )
        by_seed = defaultdict(list)
        for row in await self.session.execute(statement):
            by_seed[str(row.seed_id)].append(row)

        groups = []
        seen = set()
        for hit in hits:
            if hit.chunk_id in seen or not (rows := by_seed.get(hit.chunk_id)):
                continue
            if verify_identifiers and any(
                row.before is None
                or row.after is None
                or has_broken_identifier(row.content, row.before, row.after)
                for row in rows
            ):
                # A split identifier could establish a false target. Drop its
                # entire parent rather than silently deleting a qualifying clause.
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
