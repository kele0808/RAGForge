"""PostgreSQL admission and replay for small synchronous uploads."""

from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID

from sqlalchemy import BigInteger, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from rag.models.chunk import Chunk
from rag.models.document import Document


class UploadConflict(Exception):
    """The key is busy or its original document has been withdrawn."""


class UploadMismatch(Exception):
    """An existing key belongs to a different input."""


@dataclass(frozen=True)
class UploadResult:
    document_id: UUID
    chunk_count: int


async def reserve_upload(
    session: AsyncSession, *, owner_id: str, key: str, source: str, raw: bytes
) -> Document | UploadResult:
    """Hold admission through embedding and commit. Never persist the raw key."""
    digest = sha256(owner_id.encode() + b"\0" + key.encode()).digest()
    lock_id = int.from_bytes(digest[:8], signed=True)
    acquired = await session.scalar(
        select(func.pg_try_advisory_xact_lock(literal(lock_id, BigInteger)))
    )
    if not acquired:
        raise UploadConflict

    fingerprint = sha256(source.encode() + b"\0" + raw).hexdigest()
    doc = await session.scalar(
        select(Document)
        .where(Document.owner_id == owner_id, Document.upload_key == digest.hex())
        .execution_options(populate_existing=True)
    )
    if doc is None:
        return Document(
            source=source,
            owner_id=owner_id,
            status="ready",
            upload_key=digest.hex(),
            upload_fingerprint=fingerprint,
        )
    if doc.deleted_at is not None or doc.status != "ready":
        raise UploadConflict
    if doc.upload_fingerprint != fingerprint:
        raise UploadMismatch
    count = await session.scalar(
        select(func.count()).select_from(Chunk).where(Chunk.document_id == doc.id)
    )
    return UploadResult(doc.id, count or 0)
