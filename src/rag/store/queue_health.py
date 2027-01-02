"""Read-only, per-purpose ingestion backlog for private monitoring jobs."""

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from rag.store.database import create_runtime_engine

Report = dict[str, dict[str, int]]

# One statement timestamp partitions leases exactly once. Restrict to active
# work and unresolved charges so completed receipts never inflate the backlog.
_SNAPSHOT = text("""
    WITH work AS (
        SELECT s.evidence_only, j.state, j.created_at, j.batches, j.lease_until
        FROM public.ingestion_jobs j
        JOIN public.ingestion_sources s ON s.id=j.registration_id
        WHERE s.bucket=:bucket COLLATE "C" AND (
            j.state IN ('queued','running','uncertain')
            OR (j.state='cancelled' AND j.batches>0)
        )
    )
    SELECT p.purpose,
        count(*) FILTER (WHERE state='queued') AS queued,
        greatest(0, floor(extract(epoch FROM statement_timestamp()
          - min(created_at) FILTER (WHERE state='queued'))))::bigint AS oldest_wait_seconds,
        count(*) FILTER (WHERE state='running' AND lease_until>statement_timestamp()) AS running,
        count(*) FILTER (WHERE state='running' AND lease_until<=statement_timestamp()) AS expired,
        count(*) FILTER (WHERE state='uncertain') AS uncertain,
        coalesce(sum(batches) FILTER (WHERE state='uncertain'),0) AS reserved_batches,
        -- Cancellation fences publication but cannot recall a model request.
        count(*) FILTER (WHERE state='cancelled') AS cancelled_with_reservations,
        coalesce(sum(batches) FILTER (WHERE state='cancelled'),0) AS cancelled_reserved_batches
    FROM (VALUES (false,'indexed'),(true,'evidence_only')) p(evidence_only,purpose)
    LEFT JOIN work USING(evidence_only)
    GROUP BY p.purpose
""")


async def inspect_queue(engine: AsyncEngine, bucket: str) -> Report:
    """Refuse partial RLS views instead of reporting a false zero."""
    if not bucket.strip():
        raise ValueError("Missing ingestion bucket")
    async with asyncio.timeout(5), engine.begin() as connection:
        await connection.execute(text("SET TRANSACTION READ ONLY"))
        await connection.execute(text("SET LOCAL row_security=off"))
        await connection.execute(text("SET LOCAL statement_timeout='3s'"))
        rows = (await connection.execute(_SNAPSHOT, {"bucket": bucket})).mappings()
        return {
            row["purpose"]: {
                key: value for key, value in row.items() if key != "purpose"
            }
            for row in rows
        }


def needs_attention(report: Report, max_wait: int) -> bool:
    return any(
        group["expired"]
        or group["uncertain"]
        or group["cancelled_with_reservations"]
        or group["oldest_wait_seconds"] >= max_wait
        for group in report.values()
    )


class _PrivateParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # Unknown flags and invalid argument values may contain operator secrets.
        self.exit(2, "Invalid queue inspection arguments\n")


async def main(argv: Sequence[str] | None = None) -> int:
    parser = _PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--max-wait-seconds", type=int, default=300)
    args = parser.parse_args(argv)
    if args.max_wait_seconds < 1:
        parser.error("Wait threshold must be positive")
    try:
        # Configuration validation errors may contain sensitive environment values.
        from rag.config import settings

        if (
            "database_url" not in settings.model_fields_set
            or not settings.ingestion_bucket
        ):
            raise ValueError("Missing monitoring configuration")
        engine = create_runtime_engine(settings.database_url)
        try:
            report = await inspect_queue(engine, settings.ingestion_bucket)
        finally:
            await engine.dispose()
    except Exception:
        # Driver exceptions can include connection strings or parameter values.
        print("Queue inspection unavailable", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return int(needs_attention(report, args.max_wait_seconds))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
