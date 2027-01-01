from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from rag.config import settings
from rag.store.directory import owned_by, principal_id, verify_writer
from rag.store.models import Chunk, Document


@dataclass(frozen=True)
class NewChunk:
    """
    入库时描述，要插一条chunk，frozen表示不可变，防止被下游偷改
    """

    content: str
    chunk_index: int
    embedding: list[float] | None
    page: int | None = None
    parent_index: int | None = None
    section_start: int | None = None
    split_version: str | None = None


class Repository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_document(
        self,
        *,
        source: str,
        owner_id: str,
        chunks: list[NewChunk],
    ) -> uuid.UUID:
        doc = Document(source=source, owner_id=owner_id, status="ready")
        await self.insert_document(doc, chunks)
        await self.session.commit()
        return doc.id

    async def insert_document(self, doc: Document, chunks: list[NewChunk]) -> None:
        """Flush a document and its chunks under the caller's transaction."""
        for c in chunks:
            if doc.evidence_only and c.embedding is None:
                continue
            if c.embedding is None or doc.evidence_only:
                raise ValueError("Embedding does not match document purpose")
            if len(c.embedding) != settings.embedding_dim:
                raise ValueError(
                    f"embedding dim mismatch, got {len(c.embedding)}, expected {settings.embedding_dim}"
                )
        self.session.add(doc)
        await self.session.flush()

        # 批量建chunk，绑定到doc.id
        self.session.add_all(
            [
                Chunk(
                    document_id=doc.id,
                    content=c.content,
                    chunk_index=c.chunk_index,
                    page=c.page,
                    parent_index=c.parent_index,
                    section_start=c.section_start,
                    split_version=c.split_version,
                    embedding=c.embedding,
                    tsv=None
                    if doc.evidence_only
                    else func.to_tsvector("simple", c.content),
                )
                for c in chunks
            ]
        )

        await self.session.flush()

    async def soft_delete(self, document_id: uuid.UUID, *, owner_id: str) -> bool:
        """Do not distinguish an absent document from a different owner's."""
        async with self.session.begin():
            await verify_writer(self.session, owner_id)
            actor = principal_id(owner_id)
            if actor is not None:
                # A scoped runtime cannot UPDATE tables directly. The function
                # checks the transaction identity and only changes deleted_at.
                return bool(
                    await self.session.scalar(
                        select(func.public.withdraw_document(document_id)).where(
                            func.public.rag_actor() == actor
                        )
                    )
                )
            result = await self.session.scalar(
                update(Document)
                .where(
                    Document.id == document_id,
                    owned_by(owner_id),
                    Document.deleted_at.is_(None),
                )
                .values(deleted_at=func.now())
                .returning(Document.id)
            )
            return result is not None

    async def get_chunks_by_document(self, document_id: uuid.UUID) -> list[Chunk]:
        stmt = (
            select(Chunk)
            .where(Chunk.document_id == document_id)
            .order_by(Chunk.chunk_index)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_document(self, document_id: uuid.UUID) -> Document | None:
        return await self.session.get(Document, document_id)
