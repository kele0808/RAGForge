"""Document visibility shared by all SQL recall paths."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from rag.config import settings
from rag.models.document import Document
from rag.store.directory import owned_by, principal_id
from rag.store.row_security import DEPARTMENT_READER as _READER


def bind_read_scope(session: AsyncSession, user_id: str, *, has_history: bool) -> str:
    """Bind only the request's session, never pooled connections or graph globals."""
    if settings.department_sharing_enabled and not has_history:
        reader = principal_id(user_id)
        if reader is not None:
            session.info[_READER] = reader
            return "private-and-department"
    session.info.pop(_READER, None)
    return "private"


def visible_clause(
    user_id: str, session: AsyncSession | None = None
) -> ColumnElement[bool]:
    """Use a semi-join so overlapping grants cannot duplicate a ranked hit."""
    if not user_id.strip():
        raise ValueError("user_id is required")
    permitted = owned_by(user_id)
    reader = principal_id(user_id)
    if (
        reader is not None
        and session is not None
        and session.info.get(_READER) == reader
    ):
        shared = select(func.public.department_documents(reader))
        permitted = permitted | Document.id.in_(shared)
    return permitted & (Document.status == "ready") & Document.deleted_at.is_(None)
