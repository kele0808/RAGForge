from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

from rag.config import settings
from rag.ingest.chunker import split_markdown
from rag.ingest.embedder import Embedder
from rag.ingest.parser import read_markdown
from rag.store.repository import NewChunk, Repository
from rag.store.uploads import UploadResult, reserve_upload


class InvalidDocument(ValueError):
    """Input cannot be ingested as Markdown."""


class DocumentTooLarge(InvalidDocument):
    """Input exceeds the synchronous processing budget."""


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
        """
        读文件 -> 切块 -> embed -> 一次写入 -> embed 失败 则不会入库
        :param path:
        :param owner_id:
        :return:
        """
        text = read_markdown(path)
        chunks = await self._chunks(text)
        return await self.repo.create_document(
            source=Path(path).name, owner_id=owner_id, chunks=chunks
        )

    async def ingest_upload(
        self, raw: bytes, *, source: str, owner_id: str, key: str
    ) -> UploadResult:
        """Process the in-memory file without interpreting its name as a path."""
        if len(raw) > settings.max_upload_bytes:
            raise DocumentTooLarge
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise InvalidDocument("Invalid UTF-8") from None
        if "\x00" in text:
            raise InvalidDocument("Invalid document text")
        async with self.repo.session.begin():
            reserved = await reserve_upload(
                self.repo.session, owner_id=owner_id, source=source, key=key, raw=raw
            )
            if isinstance(reserved, UploadResult):
                return reserved
            chunks = await self._chunks(text, max_chunks=512)
            await self.repo.insert_document(reserved, chunks)
            return UploadResult(reserved.id, len(chunks))

    async def _chunks(
        self, text: str, *, max_chunks: int | None = None
    ) -> list[NewChunk]:
        pieces = [piece for piece in self.chunker(text) if piece.strip()]
        if not pieces:
            raise InvalidDocument("no chunks")
        if max_chunks is not None and len(pieces) > max_chunks:
            raise DocumentTooLarge
        vectors = await self.embedder.embed_text(pieces)
        return [
            NewChunk(content=content, chunk_index=i, embedding=vec)
            for i, (content, vec) in enumerate(zip(pieces, vectors, strict=True))
        ]
