from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """
    Base class for all Rag models.
    """


class Principal(Base):
    """The principal UUID identifies exactly one immutable tenant membership."""

    __tablename__ = "principals"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[uuid.UUID]
    subject: Mapped[str] = mapped_column(String(128), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class LegacyBinding(Base):
    __tablename__ = "legacy_bindings"
    principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id"), primary_key=True
    )
    legacy_owner: Mapped[str] = mapped_column(String, unique=True)


class Document(Base):
    principal_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("principals.id"))
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("owner_id", "upload_key", name="uq_documents_owner_upload"),
    )
    upload_key: Mapped[str | None] = mapped_column(String(64))
    upload_fingerprint: Mapped[str | None] = mapped_column(String(64))
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    owner_id: Mapped[str] = mapped_column(String, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
