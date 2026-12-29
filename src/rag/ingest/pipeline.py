from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

from rag.ingest.chunker import split_markdown
from rag.ingest.embedder import Embedder
from rag.ingest.formats import DocumentTooLarge, InvalidDocument, Section
from rag.ingest.parser import MARKDOWN, load_file, parse_upload
from rag.store.repository import NewChunk, Repository
from rag.store.uploads import UploadResult, reserve_upload


class IngestPipeline:
    def __init__(
        self,
        repo: Repository,
        embedder: Embedder,
        chunker: Callable[[str], Sequence[str]] = split_markdown,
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
        _, raw = await asyncio.to_thread(load_file, path)
        source = Path(path).name
        sections = await parse_upload(source, raw)
        return await self.repo.create_document(
            source=source, owner_id=owner_id, chunks=await self._chunks(sections)
        )

    async def ingest_upload(
        self, raw: bytes, *, source: str, owner_id: str, key: str
    ) -> UploadResult:
        """Process the in-memory file without interpreting its name as a path."""
        async with self.repo.session.begin():
            reserved = await reserve_upload(
                self.repo.session, owner_id=owner_id, source=source, key=key, raw=raw
            )
            if isinstance(reserved, UploadResult):
                return reserved
            # Admission precedes expensive parsing. Failed workers roll back the key.
            sections = await parse_upload(source, raw)
            chunks = await self._chunks(sections)
            await self.repo.insert_document(reserved, chunks)
            return UploadResult(reserved.id, len(chunks))

    async def _chunks(self, sections: list[Section]) -> list[NewChunk]:
        # A chunk cannot straddle two physical pages. Number globally across them.
        pieces: list[tuple[str, int | None]] = []
        for section in sections:
            for piece in self.chunker(section.text):
                if piece.strip():
                    pieces.append((piece, section.page))
                    if len(pieces) > 512:
                        raise DocumentTooLarge
        if not pieces:
            raise InvalidDocument("no chunks")
        vectors = await self.embedder.embed_text([text for text, _ in pieces])
        return [
            NewChunk(content=text, chunk_index=i, embedding=vector, page=page)
            for i, ((text, page), vector) in enumerate(
                zip(pieces, vectors, strict=True)
            )
        ]
