"""Redacted, request-local observations for the authorized chat path."""

from dataclasses import dataclass
from typing import Literal

from rag.domain import ChunkHit
from rag.generate.citations import EvidenceIndex
from rag.generate.context import PackedContext


@dataclass
class ChatTrace:
    """Retain only counts and fixed categories, never group or identifier values."""

    packing: Literal[
        "skipped", "empty", "missing_targets", "budget", "greedy", "repacked"
    ] = "skipped"
    snapshot: Literal["skipped", "pending", "match", "mismatch"] = "skipped"
    groups: int = 0
    chunks: int = 0
    input_bytes: int = 0

    def record_context(
        self,
        groups: list[list[ChunkHit]],
        packed: PackedContext | None,
        required: tuple[str, ...],
    ) -> None:
        self.groups = len(groups)
        if packed:
            self.chunks = len(packed.chunks)
            self.input_bytes = packed.input_bytes
            if packed.index.covers(required):
                self.packing = "repacked" if packed.repacked else "greedy"
                return

        # Only inspect already authorized groups. A missing target here does
        # not tell us whether another user or the entire corpus contains it.
        available = EvidenceIndex([hit for group in groups for hit in group])
        if not available:
            self.packing = "empty"
        elif not available.covers(required):
            self.packing = "missing_targets"
        else:
            self.packing = "budget"
