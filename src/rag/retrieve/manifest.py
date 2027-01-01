"""Shared coordinates for dedicated, fully signed Markdown sources."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePath
from uuid import UUID

from rag.retrieve.policy import PolicyEvidence

PRODUCT = r"[A-Z]{1,32}-[0-9]{1,32}"


@dataclass(frozen=True)
class SourceLine:
    chunk_id: UUID
    page: int | None
    chunk_index: int
    start: int
    end: int
    quote: str


def manifest_lines(policy: PolicyEvidence) -> Iterator[SourceLine]:
    """Keep source offsets across CRLF and structural chunk boundaries."""
    # Rendered files may hide rows outside the extracted text layer.
    if PurePath(policy.source).suffix.lower() not in {".md", ".markdown"}:
        return
    for chunk in policy.evidence:
        offset = 0
        for raw in chunk.quote.splitlines(keepends=True):
            quote = raw.removesuffix("\n").removesuffix("\r")
            yield SourceLine(
                chunk.chunk_id,
                chunk.page,
                chunk.chunk_index,
                offset,
                offset + len(quote),
                quote,
            )
            offset += len(raw)
