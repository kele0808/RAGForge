from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

from rag.config import settings
from rag.ingest.formats import DocumentTooLarge, InvalidDocument, Section
from rag.ingest.hierarchy import Piece, plan_chunks
from rag.ingest.parser import MARKDOWN, load_file, parse_upload
from rag.providers.embeddings import Embedder
from rag.store.directory import verify_writer
from rag.store.repository import NewChunk, Repository
from rag.store.uploads import UploadResult, reserve_upload


class ReviewRequired(PermissionError):
    """Synchronous ingestion cannot establish an approved object version."""


def _require_sync_ingestion() -> None:
    if settings.reviewed_only:
        raise ReviewRequired


class IngestPipeline:
    def __init__(
        self,
        repo: Repository,
        embedder: Embedder,
        chunker: Callable[[str], Sequence[str]] | None = None,
    ) -> None:
        self.repo = repo
        self.embedder = embedder
        self.chunker = chunker

    async def ingest_markdown(self, path: str, *, owner_id: str) -> uuid.UUID:
        """Keep the original Markdown-only entry point for existing callers."""
        if Path(path).suffix.lower() not in MARKDOWN:
            raise InvalidDocument("not a markdown file")
        return await self.ingest_file(path, owner_id=owner_id)

    async def ingest_file(self, path: str, *, owner_id: str) -> uuid.UUID:
        """Read a trusted local path and share the HTTP extraction contract."""
        _require_sync_ingestion()
        _, raw = await asyncio.to_thread(load_file, path)
        source = Path(path).name
        sections = await parse_upload(source, raw)
        return await self.repo.create_document(
            source=source,
            owner_id=owner_id,
            chunks=await prepare_chunks(sections, self.embedder, self.chunker),
        )

    async def ingest_upload(
        self, raw: bytes, *, source: str, owner_id: str, key: str
    ) -> UploadResult:
        """Process the in-memory file without interpreting its name as a path."""
        _require_sync_ingestion()
        async with self.repo.session.begin():
            reserved = await reserve_upload(
                self.repo.session, owner_id=owner_id, source=source, key=key, raw=raw
            )
            if isinstance(reserved, UploadResult):
                await verify_writer(self.repo.session, owner_id)
                return reserved
            # Admission precedes expensive parsing. Failed workers roll back the key.
            sections = await parse_upload(source, raw)
            chunks = await prepare_chunks(sections, self.embedder, self.chunker)
            await verify_writer(self.repo.session, owner_id)
            await self.repo.insert_document(reserved, chunks)
            return UploadResult(reserved.id, len(chunks))


async def prepare_chunks(
    sections: list[Section],
    embedder: Embedder | None,
    chunker: Callable[[str], Sequence[str]] | None = None,
) -> list[NewChunk]:
    """Build the complete publication batch without acquiring a database session."""
    if chunker is None:
        pieces = await plan_chunks(sections, embedder)
    else:
        # Custom chunkers do not promise exact offsets or hierarchy.
        pieces = []
        for section in sections:
            for value in chunker(section.text):
                if value.strip():
                    pieces.append(Piece(value, section.page))
                    if len(pieces) > 512:
                        raise DocumentTooLarge
    if not pieces:
        raise InvalidDocument("no chunks")
    # A restricted registration deliberately carries no model capability.
    vectors = (
        [None] * len(pieces)
        if embedder is None
        else await embedder.embed_text([piece.content for piece in pieces])
    )
    return [
        NewChunk(
            content=piece.content,
            chunk_index=i,
            embedding=vector,
            page=piece.page,
            parent_index=piece.parent_index,
            section_start=piece.start,
            split_version=piece.version,
        )
        for i, (piece, vector) in enumerate(zip(pieces, vectors, strict=True))
    ]
