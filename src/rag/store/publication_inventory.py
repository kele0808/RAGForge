"""Read-only, aggregate cutover report. Run with a trusted maintenance login."""

import asyncio
import json

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from rag.config import settings
from rag.store.database import create_runtime_engine


async def inventory(engine: AsyncEngine) -> dict[str, int]:
    """Reject partial views. row_security=off raises on filtering, never bypasses it."""
    async with engine.begin() as connection:
        await connection.execute(text("SET TRANSACTION READ ONLY"))
        await connection.execute(text("SET LOCAL row_security=off"))
        await connection.execute(text("SET LOCAL statement_timeout='30s'"))
        row = (
            (
                await connection.execute(
                    text("""
            SELECT count(*) AS total,
                count(*) FILTER (WHERE deleted_at IS NOT NULL) AS withdrawn,
                count(*) FILTER (WHERE deleted_at IS NULL AND status<>'ready') AS pending_or_failed,
                count(*) FILTER (WHERE deleted_at IS NULL AND status='ready'
                    AND publication_job_id IS NULL) AS unreviewed,
                count(*) FILTER (WHERE deleted_at IS NULL AND status='ready'
                    AND publication_job_id IS NOT NULL) AS published
            FROM public.documents
        """)
                )
            )
            .mappings()
            .one()
        )
        return dict(row)


async def main() -> None:
    engine = create_runtime_engine(settings.database_url)
    try:
        print(json.dumps(await inventory(engine), sort_keys=True))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        raise SystemExit("Full publication inventory unavailable") from None
