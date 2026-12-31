"""Administrator-approved binding for historical uploads."""

import uuid

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from rag.store.models.base import Base


class LegacyBinding(Base):
    __tablename__ = "legacy_bindings"
    principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id"), primary_key=True
    )
    legacy_owner: Mapped[str] = mapped_column(String, unique=True)
