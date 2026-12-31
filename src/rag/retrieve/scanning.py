"""Bound filtered vector scans without changing the caller's transaction policy."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import func, literal, select, text, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from rag.config import Settings, settings
from rag.store.models import Chunk, Document


@asynccontextmanager
async def scan_budget(
    session: AsyncSession, largest_route: int, config: Settings = settings
) -> AsyncIterator[None]:
    """Rollback a read-only savepoint even on success to restore all local GUCs."""
    async with asyncio.timeout(config.vector_scan_timeout_ms / 1000):
        scope = await session.begin_nested()
        try:
            supported = await session.scalar(
                text("""
                SELECT string_to_array(extversion, '.')::int[] >= ARRAY[0,8]
                FROM pg_extension WHERE extname='vector'
            """)
            )
            if not supported:
                raise RuntimeError("Filtered scans require pgvector >= 0.8")
            await session.execute(
                text("""
                SELECT set_config('hnsw.iterative_scan','strict_order',true),
                       set_config('hnsw.ef_search',:ef,true),
                       set_config('hnsw.max_scan_tuples',:tuples,true),
                       set_config('hnsw.scan_mem_multiplier','1',true),
                       set_config('statement_timeout',
                         least(nullif(setting::int,0), :timeout)::text,true)
                FROM pg_settings WHERE name='statement_timeout'
            """),
                {
                    "ef": str(min(1000, max(40, largest_route))),
                    "tuples": str(config.hnsw_max_scan_tuples),
                    "timeout": config.vector_scan_timeout_ms,
                },
            )
            yield
        finally:
            await scope.rollback()


def filtered_neighbors(
    vector: list[float], visibility: ColumnElement[bool], k: int, limit: int
):
    """Select exactly one branch in one snapshot. Never rank a truncated subset."""
    allowed = visibility & (func.vector_norm(Chunk.embedding) > 0)
    distance = Chunk.embedding.cosine_distance(vector)
    approximate = (
        select(Chunk.id, distance.label("distance"), literal("iterative").label("path"))
        .join(Document, Document.id == Chunk.document_id)
        .where(allowed)
        .order_by(distance)
        .limit(k)
    )
    if not limit:
        ranked = approximate.subquery()
    else:
        # Materialization prevents the planner from reusing ANN for exact ranking.
        subset = (
            select(Chunk.id, Chunk.embedding)
            .join(Document, Document.id == Chunk.document_id)
            .where(allowed)
            .limit(limit + 1)
            .cte("authorized_vectors")
            .prefix_with("MATERIALIZED")
        )
        fits = select(func.count()).select_from(subset).scalar_subquery() <= limit
        exact_distance = subset.c.embedding.cosine_distance(vector)
        exact = (
            select(
                subset.c.id,
                exact_distance.label("distance"),
                literal("exact").label("path"),
            )
            .where(fits)
            .order_by(exact_distance, subset.c.id)
            .limit(k)
        )
        ranked = union_all(exact, approximate.where(~fits)).subquery()
    # Fetch passage text only for the winners, not for every probed vector.
    return (
        select(
            Chunk.id,
            Chunk.document_id,
            Chunk.content,
            Document.source,
            Chunk.page,
            (1 - ranked.c.distance).label("score"),
            ranked.c.path,
        )
        .select_from(ranked)
        .join(Chunk, Chunk.id == ranked.c.id)
        .join(Document, Document.id == Chunk.document_id)
        .where(visibility)
        .order_by(ranked.c.distance, Chunk.id)
    )
