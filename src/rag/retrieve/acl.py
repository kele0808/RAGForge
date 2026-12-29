"""Document visibility shared by all SQL recall paths."""

from sqlalchemy.sql.elements import ColumnElement

from rag.models.document import Document


def visible_clause(user_id: str) -> ColumnElement[bool]:
    """Validate identity before external work and filter before ranking."""
    if not user_id.strip():
        raise ValueError("user_id is required")
    return (
        (Document.owner_id == user_id)
        & (Document.status == "ready")
        & Document.deleted_at.is_(None)
    )
