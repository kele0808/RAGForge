from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from rag.store.models.base import Base


class Document(Base):
    principal_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("principals.id"))
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("owner_id", "upload_key", name="uq_documents_owner_upload"),
    )
    # The deferred composite FK is managed by Alembic with the SQL-only job table.
    evidence_only: Mapped[bool] = mapped_column(default=False, server_default="false")
    publication_job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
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
