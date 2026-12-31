"""Trusted gateway identities resolve to one immutable tenant membership."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from rag.models.document import Document, Principal

# Slash cannot occur in a gateway header. Only the directory issues scoped IDs.
_PREFIX = "principal/"


class InactivePrincipal(PermissionError):
    """Do not distinguish an unknown subject from a revoked membership."""


async def resolve_subject(session: AsyncSession, subject: str) -> str:
    key = await session.scalar(
        select(Principal.id).where(Principal.subject == subject, Principal.active)
    )
    if key is None:
        raise InactivePrincipal
    return f"{_PREFIX}{key}"


def principal_id(owner: str) -> UUID | None:
    return UUID(owner.removeprefix(_PREFIX)) if owner.startswith(_PREFIX) else None


def owned_by(owner: str) -> ColumnElement[bool]:
    key = principal_id(owner)
    if key is None:
        # Only trusted offline callers can use the pre-directory namespace.
        return Document.principal_id.is_(None) & (Document.owner_id == owner)
    active = select(Principal.id).where(Principal.id == key, Principal.active).exists()
    return (Document.principal_id == key) & active


async def require_active(session: AsyncSession, owner: str) -> None:
    """Check a fresh snapshot before sending each batch without holding a row lock."""
    key = principal_id(owner)
    if key is None or not await session.scalar(
        select(Principal.active).where(Principal.id == key)
    ):
        raise InactivePrincipal


async def verify_writer(session: AsyncSession, owner: str) -> None:
    """Serialize final admission with revocation, after expensive model work."""
    key = principal_id(owner)
    if key is not None and not await session.scalar(
        select(func.public.lock_active_principal(key))
    ):
        raise InactivePrincipal
