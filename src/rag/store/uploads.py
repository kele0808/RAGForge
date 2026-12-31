"""PostgreSQL admission and replay for small synchronous uploads."""

from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID

from sqlalchemy import BigInteger, Text, cast, func, literal, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from rag.models.chunk import Chunk
from rag.models.document import Document, LegacyBinding
from rag.store.directory import owned_by, principal_id, require_active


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
    scope = principal_id(owner_id)
    keys = [digest.hex()]
    if scope is not None:
        # The original key is never stored. Reconstruct its digest only under
        # the one legacy owner verified for this exact membership.
        legacy = await session.scalar(
            select(LegacyBinding.legacy_owner).where(
                LegacyBinding.principal_id == scope
            )
        )
        if legacy is not None:
            keys.append(sha256(legacy.encode() + b"\0" + key.encode()).hexdigest())
    # A withdrawal between two READ COMMITTED statements would hide the
    # chunks but leave a stale success. Read replay metadata in one snapshot.
    chunk_count = (
        select(func.count())
        .select_from(Chunk)
        .where(Chunk.document_id == Document.id)
        .correlate(Document)
        .scalar_subquery()
    )
    result = await session.execute(
        select(Document, chunk_count)
        .where(owned_by(owner_id), Document.upload_key.in_(keys))
        .execution_options(populate_existing=True)
    )
    replay = result.one_or_none()
    if replay is None:
        # Revocation can also hide a replay. Do not interpret it as new work.
        if scope is not None:
            await require_active(session, owner_id)
            # RLS hides tombstones, but their keys must remain reserved.
            if await session.scalar(
                select(func.public.upload_withdrawn(cast(keys, ARRAY(Text))))
            ):
                raise UploadConflict
        return Document(
            principal_id=scope,
            source=source,
            owner_id=owner_id,
            status="ready",
            upload_key=digest.hex(),
            upload_fingerprint=fingerprint,
        )
    doc, count = replay
    if doc.deleted_at is not None or doc.status != "ready":
        raise UploadConflict
    if doc.upload_fingerprint != fingerprint:
        raise UploadMismatch
    return UploadResult(doc.id, count)
