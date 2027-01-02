"""Short worker transactions. An attempt number fences out prior lease holders."""

from array import array
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from rag.config import settings
from rag.store.directory import verify_writer
from rag.store.models import Document
from rag.store.repository import NewChunk, Repository


class LeaseLost(Exception):
    """Stop processing without touching a newer attempt."""


@dataclass(frozen=True)
class Lease:
    id: UUID
    principal_id: UUID
    registration_id: UUID
    attempt: int

    @property
    def owner(self) -> str:
        return f"principal/{self.principal_id}"

    def params(self) -> dict[str, UUID | int]:
        return {
            "job": self.id,
            "actor": self.principal_id,
            "attempt": self.attempt,
            "registration": self.registration_id,
        }


async def claim_job(session: AsyncSession, *, local_only: bool = False) -> Lease | None:
    """Reap at most 32 abandoned attempts, then claim one without blocking peers."""
    async with session.begin():
        # A lost response after dispatch may still be billable. Never auto-replay it.
        await session.execute(
            text("""
            WITH expired AS (
              SELECT id FROM public.ingestion_jobs
              WHERE registration_id IN (SELECT id FROM public.ingestion_sources WHERE bucket=:bucket) AND state='running' AND lease_until<=clock_timestamp()
                AND (batches>0 OR attempt>=3)
              ORDER BY created_at,id LIMIT 32 FOR UPDATE SKIP LOCKED
            )
            UPDATE public.ingestion_jobs j SET lease_until=NULL,
              state=CASE WHEN batches>0 THEN 'uncertain' ELSE 'failed' END
            FROM expired WHERE j.id=expired.id
        """),
            {"bucket": settings.ingestion_bucket},
        )
        row = (
            await session.execute(
                text("""
            WITH candidate AS (
              SELECT id FROM public.ingestion_jobs
              WHERE registration_id IN (SELECT id FROM public.ingestion_sources WHERE bucket=:bucket AND (NOT :local_only OR evidence_only)) AND state IN ('queued','running') AND batches=0 AND attempt<3
                AND (state='queued' OR lease_until<=clock_timestamp())
              ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE public.ingestion_jobs j SET state='running',attempt=attempt+1,
                lease_until=clock_timestamp()+interval '120 seconds'
            FROM candidate WHERE j.id=candidate.id
            RETURNING j.id,j.principal_id,j.registration_id,j.attempt
        """),
                {"bucket": settings.ingestion_bucket, "local_only": local_only},
            )
        ).one_or_none()
        return Lease(*row) if row else None


_FENCE = """
    id=:job AND principal_id=:actor AND registration_id=:registration
    AND state='running' AND attempt=:attempt AND lease_until>clock_timestamp()
"""


@dataclass(frozen=True)
class ApprovedSource:
    bucket: str
    object_key: str
    version_id: str
    source: str
    raw_digest: str
    review_digest: str
    evidence_only: bool = False


async def _approval(session: AsyncSession, lease: Lease) -> ApprovedSource:
    # Lock the immutable approval through this short admission or publication.
    await verify_writer(session, lease.owner)
    await session.execute(text("SET LOCAL rag.evidence_access = 'publish'"))
    row = (
        await session.execute(
            text("""
        SELECT bucket,object_key,version_id,source,raw_digest,review_digest,evidence_only
        FROM public.reviewed_source(:registration,:actor,:bucket)
    """),
            lease.params() | {"bucket": settings.ingestion_bucket},
        )
    ).one_or_none()
    if not row:
        raise LeaseLost
    return ApprovedSource(*row)


async def source_for(session: AsyncSession, lease: Lease) -> ApprovedSource:
    async with session.begin():
        approved = await _approval(session, lease)
        if not await session.scalar(
            text(f"SELECT true FROM public.ingestion_jobs WHERE {_FENCE}"),
            lease.params(),
        ):
            raise LeaseLost
        return approved


async def authorize_batch(session: AsyncSession, lease: Lease) -> UUID:
    """Durably reserve one dispatch before leaving the database transaction."""
    async with session.begin():
        if (await _approval(session, lease)).evidence_only:
            raise LeaseLost
        reference = await session.scalar(
            text(f"""
            UPDATE public.ingestion_jobs SET batches=batches+1
            WHERE {_FENCE} AND batches<16
            AND EXISTS (SELECT FROM public.principals WHERE id=:actor AND active)
            RETURNING batch_refs[batches]
        """),
            lease.params(),
        )
        if reference is None:
            raise LeaseLost
        return reference


async def publish(
    session: AsyncSession, lease: Lease, source: str, chunks: list[NewChunk]
) -> None:
    """Fence both sides of the flush. A lost lease rolls back the entire index."""
    if not chunks:
        raise ValueError("Empty publication")
    async with session.begin():
        approved = await _approval(session, lease)
        if not approved.evidence_only and any(
            c.embedding is None or not any(array("f", c.embedding)) for c in chunks
        ):
            raise ValueError("Missing vector evidence")
        if approved.source != source:
            raise LeaseLost
        if not await session.scalar(
            text(f"""
            SELECT true FROM public.ingestion_jobs WHERE {_FENCE}
            AND (batches=0)=:restricted FOR UPDATE
        """),
            lease.params() | {"restricted": approved.evidence_only},
        ):
            raise LeaseLost
        document = Document(
            source=source,
            owner_id=lease.owner,
            principal_id=lease.principal_id,
            publication_job_id=lease.id,
            evidence_only=approved.evidence_only,
            status="ready",
        )
        await Repository(session).insert_document(document, chunks)
        if not await session.scalar(
            text(f"""
            UPDATE public.ingestion_jobs SET state='ready',lease_until=NULL,document_id=:doc
            WHERE {_FENCE} AND EXISTS (SELECT FROM public.reviewed_source(:registration,:actor,:bucket)) RETURNING true
        """),
            lease.params() | {"doc": document.id, "bucket": approved.bucket},
        ):
            raise LeaseLost


async def fail_job(session: AsyncSession, lease: Lease) -> None:
    """Never overwrite cancellation, a committed receipt or another generation."""
    async with session.begin():
        await session.execute(
            text(f"""
            UPDATE public.ingestion_jobs SET lease_until=NULL,
              state=CASE WHEN batches>0 THEN 'uncertain' ELSE 'failed' END
            WHERE {_FENCE}
        """),
            lease.params(),
        )
