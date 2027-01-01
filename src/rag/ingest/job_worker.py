"""Independent, single-slot worker. No provider calls inside database transactions."""

import asyncio
import logging
from contextlib import suppress
from functools import partial

from openai import AsyncOpenAI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rag.config import settings
from rag.ingest.formats import InvalidDocument
from rag.ingest.object_source import (
    StorageUnavailable,
    VersionStore,
    open_store,
    read_version,
)
from rag.ingest.parser import parse_upload
from rag.ingest.pipeline import prepare_chunks
from rag.ingest.review import review_digest
from rag.providers.egress import require_egress
from rag.providers.embeddings import Embedder
from rag.store.database import create_runtime_engine
from rag.store.jobs import authorize_batch, claim_job, fail_job, publish, source_for
from rag.store.row_security import bind_transactions, check_ingestion_role

logger = logging.getLogger(__name__)


async def run_one(
    sessions: async_sessionmaker[AsyncSession],
    storage: VersionStore,
    client: AsyncOpenAI,
) -> bool:
    if not settings.ingestion_bucket:
        raise RuntimeError("No reviewed object store")
    require_egress("document_embedding")
    async with sessions() as session:
        lease = await claim_job(session)
        if lease is None:
            return False
        bind_transactions(session, lease.owner)
        try:
            async with asyncio.timeout(110):
                source = await source_for(session, lease)
                # A cancelled waiter cannot stop a blocking SDK thread. Drain the
                # single transfer before closing the client or accepting another.
                transfer = asyncio.create_task(
                    asyncio.to_thread(read_version, storage, source)
                )
                try:
                    raw = await asyncio.shield(transfer)
                except asyncio.CancelledError:
                    with suppress(Exception):
                        await transfer
                    raise
                sections = await parse_upload(source.source, raw)
                if review_digest(source.source, raw, sections) != source.review_digest:
                    raise InvalidDocument("Review does not match parser output")
                embedder = Embedder(
                    client,
                    settings.embedding_model,
                    settings.embedding_dim,
                    purpose="document_embedding",
                    before_batch=partial(authorize_batch, session, lease),
                )
                chunks = await prepare_chunks(sections, embedder)
                await publish(session, lease, source.source, chunks)
            return True
        except StorageUnavailable:
            raise
        except Exception:
            # Neither object keys nor SQL/provider exception text are safe to log.
            logger.warning("Ingestion attempt stopped")
        # Keep the first exception out of any cleanup traceback.
        async with sessions() as cleanup:
            await fail_job(cleanup, lease)
        return True


async def main() -> None:
    if not settings.ingestion_bucket or not settings.openai_api_key:
        raise RuntimeError("Worker configuration incomplete")
    require_egress("document_embedding")
    engine = create_runtime_engine(settings.database_url)
    try:
        await check_ingestion_role(engine, worker=True)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        with open_store() as storage:
            async with AsyncOpenAI(
                api_key=settings.openai_api_key, max_retries=0
            ) as client:
                while True:
                    try:
                        if not await run_one(sessions, storage, client):
                            await asyncio.sleep(2)
                    except StorageUnavailable:
                        logger.warning("Object storage unavailable, pausing ingestion")
                        await asyncio.sleep(30)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        raise SystemExit("Ingestion worker stopped") from None
