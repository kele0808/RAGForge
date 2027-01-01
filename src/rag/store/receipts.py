"""Narrow database operations available to an authenticated API session."""

from hashlib import sha256
from uuid import UUID

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from rag.config import settings
from rag.store.uploads import UploadConflict, UploadMismatch


async def read_receipt(
    session: AsyncSession, job_id: UUID, *, cancel: bool
) -> RowMapping | None:
    return (
        (
            await session.execute(
                text("SELECT * FROM public.ingestion_receipt(:id,:cancel)"),
                {"id": job_id, "cancel": cancel},
            )
        )
        .mappings()
        .one_or_none()
    )


async def accept_registration(
    session: AsyncSession, owner: str, registration: UUID, key: str
) -> UUID | None:
    """The database uses its transaction identity to validate ownership."""
    digest = sha256(owner.encode() + b"\0jobs\0" + key.encode()).hexdigest()
    row = (
        await session.execute(
            text("SELECT * FROM public.accept_ingestion(:reg,:digest,:bucket)"),
            {
                "reg": registration,
                "digest": digest,
                "bucket": settings.ingestion_bucket,
            },
        )
    ).one_or_none()
    if row is None:
        return None
    if row.result == 409:
        raise UploadConflict
    if row.result == 422:
        raise UploadMismatch
    return row.job
