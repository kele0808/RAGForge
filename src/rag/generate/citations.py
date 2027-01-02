"""Bind model selections exclusively to the authorized retrieval snapshot."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from rag.domain import Answer, AnswerStatus, ChunkHit, Citation
from rag.domain.identifiers import identifiers
from rag.generate.completion import parse_object

logger = logging.getLogger(__name__)
MAX_SELECTIONS = 16
_BOUNDARY = re.compile(r"[。！？!?]+[”’」』）]*|\.(?=\s|$)|[\r\n]+")
_MARKER = re.compile(r"\[([+-]?\d+)\]")
_NUMBER = re.compile(r"[1-9][0-9]{0,8}")


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    n: int
    unit: int


class SelectionResponse(BaseModel):
    """Shared wire schema for the provider and the local validator."""

    model_config = ConfigDict(extra="forbid", strict=True)
    selections: list[Selection]


def no_evidence() -> Answer:
    return Answer("未在资料中找到相关内容。", [], AnswerStatus.NO_EVIDENCE)


def invalid_evidence() -> Answer:
    # Validation errors may echo model input, including sensitive passages.
    logger.warning("Rejected unverifiable generation output")
    return Answer("无法核验引用，暂不能回答。", [], AnswerStatus.INVALID_EVIDENCE)


@dataclass(frozen=True)
class _Span:
    n: int
    hit: ChunkHit
    start: int
    end: int

    @property
    def quote(self) -> str:
        return self.hit.content[self.start : self.end]

    def citation(self, marker_start: int) -> Citation:
        return Citation(
            self.n,
            self.hit.chunk_id,
            self.hit.document_id,
            self.hit.source,
            self.hit.page,
            self.quote,
            chunk_range=(self.start, self.end),
            answer_range=(marker_start, marker_start + len(f"[{self.n}]")),
        )


class EvidenceIndex:
    """Model-visible unit IDs refer to fixed slices, never model-supplied offsets."""

    def __init__(self, chunks: Sequence[ChunkHit]) -> None:
        # Flat legacy callers have no trusted parent relationship. Never infer
        # siblings from a shared page, source name or consecutive ranking.
        self.chunks = tuple(chunks)
        self._parents = {n: range(n, n + 1) for n in range(1, len(chunks) + 1)}
        self._units: dict[tuple[int, int], _Span] = {}
        for n, hit in enumerate(self.chunks, 1):
            text = hit.content
            start = unit = 0
            for end in [m.end() for m in _BOUNDARY.finditer(text)] + [len(text)]:
                raw = text[start:end]
                quote = raw.strip()
                if quote:
                    unit += 1
                    left = start + len(raw) - len(raw.lstrip())
                    self._units[n, unit] = _Span(n, hit, left, left + len(quote))
                start = end

    @classmethod
    def from_groups(cls, groups: Sequence[Sequence[ChunkHit]]) -> EvidenceIndex:
        """Freeze authorized group boundaries before awaiting model output."""
        index = cls(tuple(hit for group in groups for hit in group))
        start = 1
        for group in groups:
            if len({(h.document_id, h.source, h.page) for h in group}) > 1:
                raise ValueError("Inconsistent evidence parent")
            parent = range(start, start + len(group))
            for n in parent:
                index._parents[n] = parent
            start = parent.stop
        return index

    def __bool__(self) -> bool:
        return bool(self._units)

    def passages(self) -> list[dict[str, int | str]]:
        return [
            {"n": n, "unit": unit, "text": span.quote}
            for (n, unit), span in self._units.items()
        ]

    def covers(self, required: tuple[str, ...]) -> bool:
        """Only visible units count, excluding metadata and historical turns."""
        return not required or set(required).issubset(self.visible_identifiers())

    def visible_identifiers(self) -> set[str]:
        """Use the same unit boundaries for context planning and validation."""
        return {
            code for span in self._units.values() for code in identifiers(span.quote)
        }

    def resolve(self, raw: str, *, required: tuple[str, ...] = ()) -> Answer:
        try:
            data = parse_object(raw)
            choices = SelectionResponse.model_validate(data).selections
        except (ValueError, RecursionError):
            return invalid_evidence()

        if not choices:
            return no_evidence()
        keys = dict.fromkeys((item.n, item.unit) for item in choices)
        if len(choices) > MAX_SELECTIONS or not keys.keys() <= self._units.keys():
            return invalid_evidence()

        # Recheck the actual selection, never the full source or model output.
        if required and not set(required).issubset(
            code for key in keys for code in identifiers(self._units[key].quote)
        ):
            return invalid_evidence()

        lines, citations = [], []
        offset = 0
        # Expand only after every selected unit passes the strict gate. A
        # sibling may contain a mandatory exception but cannot rescue a wrong ID.
        parents = dict.fromkeys(self._parents[n] for n, _ in keys)
        for parent in parents:
            for n in parent:
                hit = self.chunks[n - 1]
                span = _Span(n, hit, 0, len(hit.content))
                line = f"{hit.content}[{n}]"
                lines.append(line)
                citations.append(span.citation(offset + len(hit.content)))
                offset += len(line) + 1  # Newline between stored chunks.
        return Answer("\n".join(lines), citations, AnswerStatus.EXTRACTED)


def parse_citation_numbers(text: str) -> list[int]:
    """Return distinct canonical references in first-seen order."""
    return list(
        dict.fromkeys(
            int(token) for token in _MARKER.findall(text) if _NUMBER.fullmatch(token)
        )
    )


def bind_citations(text: str, chunks: Sequence[ChunkHit]) -> list[Citation]:
    """Compatibility previews are not evidence of semantic support."""
    citations = []
    for n in parse_citation_numbers(text):
        if n <= len(chunks):
            hit = chunks[n - 1]
            span = _Span(n, hit, 0, min(200, len(hit.content)))
            citations.append(span.citation(text.index(f"[{n}]")))
    return citations


def compatible_answer(text: str, chunks: Sequence[ChunkHit]) -> Answer:
    retained: list[str] = []

    def keep_valid(match: re.Match[str]) -> str:
        token = match[1]
        if _NUMBER.fullmatch(token) and int(token) <= len(chunks):
            retained.append(token)
            return match[0]
        return ""

    cleaned = _MARKER.sub(keep_valid, text).strip()
    # Removing [99] from [1[99]] would otherwise invent a trusted [1].
    if not cleaned or _MARKER.findall(cleaned) != retained:
        return invalid_evidence()
    return Answer(cleaned, bind_citations(cleaned, chunks), AnswerStatus.UNVERIFIED)
