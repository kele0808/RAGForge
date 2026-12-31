"""Synthetic pgvector comparison. Run as a standalone process on a scratch DB."""

import asyncio
import json
from contextlib import nullcontext
from statistics import mean, median
from time import perf_counter

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from rag.config import settings
from rag.eval.runner import prepare_tables
from rag.retrieve.scanning import scan_budget
from rag.retrieve.vector import VectorSearcher


def overlap(exact: dict[str, float], found: dict[str, float]) -> float | None:
    """Credit tied alternatives without letting them replace nearer neighbors."""
    if not exact:
        return None
    cutoff = min(exact.values())
    closer = {key for key, score in exact.items() if score > cutoff}
    ties = sum(score == cutoff for score in found.values())
    return (
        len(closer.intersection(found)) + min(len(exact) - len(closer), ties)
    ) / len(exact)


class ProbeEncoder:
    async def embed_text(self, texts):
        import random

        vectors = []
        for seed in texts:
            rng = random.Random(seed)
            vectors.append([rng.random() - 0.5 for _ in range(32)] + [0.0] * 1504)
        return vectors


async def _seed(session: AsyncSession):
    await prepare_tables(session)
    for sql in (
        "SELECT setseed(0.42)",
        """INSERT INTO pg_temp.documents(id,source,status,owner_id)
        SELECT md5(i::text)::uuid,'probe','ready',
            CASE WHEN i%100=0 THEN 'one' WHEN i%10=1 THEN 'ten' ELSE 'other' END
        FROM generate_series(1,3000) i""",
        """INSERT INTO pg_temp.chunks(id,document_id,content,chunk_index,embedding)
        SELECT md5(i::text)::uuid,md5(i::text)::uuid,'probe',0,
          (array(SELECT random()-0.5 FROM generate_series(1,32) j WHERE i>0)
          || array_fill(0::float8,ARRAY[1504]))::vector
        FROM generate_series(1,3000) i""",
        "CREATE UNIQUE INDEX probe_docs ON pg_temp.documents(id)",
        "CREATE UNIQUE INDEX probe_chunks ON pg_temp.chunks(id)",
        "CREATE INDEX probe_ann ON pg_temp.chunks USING hnsw(embedding vector_cosine_ops)",
        "ANALYZE pg_temp.documents",
        "ANALYZE pg_temp.chunks",
        "SET LOCAL enable_seqscan = off",
        "SET LOCAL hnsw.iterative_scan = off",
        "SET LOCAL hnsw.ef_search = 40",
    ):
        await session.execute(text(sql))


def _active_ann(node):
    return (node.get("Index Name") == "probe_ann" and node["Actual Loops"] > 0) or any(
        _active_ann(child) for child in node.get("Plans", [])
    )


async def _compare(session: AsyncSession, owner: str):
    connection = await session.connection()
    statements = []

    @event.listens_for(connection.sync_connection, "before_cursor_execute")
    def capture(conn, cursor, statement, parameters, context, executemany):
        if "<=>" in statement and not statement.startswith("EXPLAIN"):
            statements[:] = [(statement, parameters)]

    try:
        reference = []
        for name, timeout, limit in (
            ("exact", 5000, 4096),
            ("iteration_off", 0, 0),
            ("iterative", 5000, 0),
            ("adaptive", 5000, 256),
        ):
            config = settings.model_copy(
                update={
                    "vector_scan_timeout_ms": timeout,
                    "vector_exact_limit": limit,
                    "hnsw_max_scan_tuples": 5000,
                }
            )
            searcher = VectorSearcher(session, ProbeEncoder(), config=config)
            durations, counts, scores = [], [], []
            for i in range(20):
                start = perf_counter()
                hits = await searcher.search(str(i), user_id=owner, top_k=10)
                durations.append((perf_counter() - start) * 1000)
                found = {hit.chunk_id: hit.score for hit in hits}
                if name == "exact":
                    if len(found) != 10 or searcher.scan_paths != ["exact"]:
                        raise RuntimeError("Incomplete reference")
                    reference.append(found)
                counts.append(len(found))
                scores.append(overlap(reference[i], found))
            sql, params = statements[0]
            async with scan_budget(session, 10, config) if timeout else nullcontext():
                plan = (
                    await connection.exec_driver_sql(
                        "EXPLAIN (ANALYZE, FORMAT JSON) " + sql, params
                    )
                ).scalar_one()
            ann = _active_ann(plan[0]["Plan"])
            expected_ann = name in ("iteration_off", "iterative") or (
                name == "adaptive" and owner == "ten"
            )
            if ann != expected_ann:
                raise RuntimeError(f"Unexpected index plan for {owner}/{name}")
            print(
                json.dumps(
                    {
                        "owner": owner,
                        "mode": name,
                        "ann": ann,
                        "mean_rows": mean(counts),
                        "overlap": mean(scores),
                        "median_ms": round(median(durations), 2),
                        "p95_ms": round(sorted(durations)[18], 2),
                    }
                )
            )
    finally:
        event.remove(connection.sync_connection, "before_cursor_execute", capture)


async def main():
    engine = create_async_engine(
        settings.database_url, isolation_level="REPEATABLE READ"
    )
    try:
        async with AsyncSession(engine) as session:
            await _seed(session)
            for owner in ("one", "ten"):
                await _compare(session, owner)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
