"""Plan non-overlapping children as slices of one extracted page at a time."""

import asyncio
import itertools
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass

from rag.config import settings
from rag.domain.identifiers import identifiers
from rag.ingest.formats import DocumentTooLarge, InvalidDocument, Section
from rag.providers.embeddings import Embedder, InvalidEmbeddingError

_HEADING = re.compile(r"^ {0,3}#{1,6}(?=[ \t]|$)", re.MULTILINE)
_END = re.compile(r"[。！？!?]+[”’」』）]*|\.(?=\s|$)|[\r\n]+")
_PARENT_LIMIT = 2400
_CHILD_TARGET = 400
_HARD_LIMIT = 800


@dataclass(frozen=True, slots=True)
class Piece:
    content: str
    page: int | None
    start: int | None = None
    parent_index: int | None = None
    version: str | None = None


@dataclass(frozen=True, slots=True)
class _Unit:
    start: int
    end: int


_ASCII_RUN = re.compile(r"[A-Za-z0-9_.-]+")


def _hard_ranges(text: str, left: int, right: int) -> Iterator[tuple[int, int]]:
    """Move a cut before an identifier, including any invalidating suffix."""
    if right - left > _HARD_LIMIT:
        for match in _ASCII_RUN.finditer(text, left, right):
            while left + _HARD_LIMIT <= match.start():
                yield left, left + _HARD_LIMIT
                left += _HARD_LIMIT
            if match.end() <= left + _HARD_LIMIT or "-" not in match[0]:
                continue
            if left < match.start():
                yield left, match.start()
                left = match.start()
            if match.end() - left > _HARD_LIMIT:
                # Reject an unrepresentable ticket rather than index a new ID.
                parts = [
                    text[i : min(i + _HARD_LIMIT, match.end())]
                    for i in range(left, match.end(), _HARD_LIMIT)
                ]
                if identifiers(match[0]) or any(identifiers(part) for part in parts):
                    raise InvalidDocument("Identifier exceeds passage limit")
    for start in range(left, right, _HARD_LIMIT):
        yield start, min(right, start + _HARD_LIMIT)


def _units(text: str, start: int, stop: int) -> Iterator[_Unit]:
    # Do not normalize whitespace or reconstruct sentences. The source offset
    # must survive Chinese punctuation, CRLFs and repeated passages.
    ends = [m.end() for m in _END.finditer(text, start, stop)]
    for end in [*ends, stop]:
        raw = text[start:end]
        left = start + len(raw) - len(raw.lstrip())
        right = start + len(raw.rstrip())
        for offset, stop_at in _hard_ranges(text, left, right):
            segment = text[offset:stop_at]
            if segment.strip():
                yield _Unit(
                    offset + len(segment) - len(segment.lstrip()),
                    offset + len(segment.rstrip()),
                )
        start = end


def _groups(units: list[_Unit], limit: int) -> Iterator[list[_Unit]]:
    first = 0
    for i, unit in enumerate(units):
        if i > first and unit.end - units[first].start > limit:
            yield units[first:i]
            first = i
    if units:
        yield units[first:]


def _headings(text: str) -> Iterator[int]:
    """Ignore heading-like lines inside backtick and tilde fences."""
    fence = ""
    for match in re.finditer(
        r"^ {0,3}(?P<mark>`{3,}|~{3,}|#{1,6}(?=[ \t]|$))(?P<rest>.*)$",
        text,
        re.MULTILINE,
    ):
        mark = match["mark"]
        if fence:
            if mark.startswith(fence) and not match["rest"].strip():
                fence = ""
        elif mark.startswith("#"):
            yield match.start()
        elif mark.startswith("~") or "`" not in match["rest"]:
            fence = mark


def _parents(sections: list[Section]) -> Iterator[tuple[Section, list[_Unit]]]:
    for section in sections:
        text = section.text
        starts = [0, *_headings(text), len(text)]
        for start, end in itertools.pairwise(starts):
            for group in _groups(list(_units(text, start, end)), _PARENT_LIMIT):
                yield section, group


def _distance(a: list[float], b: list[float]) -> float:
    denominator = math.hypot(*a) * math.hypot(*b)
    if not denominator or not math.isfinite(denominator) or len(a) != len(b):
        raise InvalidEmbeddingError("Invalid semantic boundary vectors")
    return 1 - math.sumprod(a, b) / denominator


async def _boundaries(
    parents: list[tuple[Section, list[_Unit]]], encoder: Embedder
) -> set[tuple[int, int]] | None:
    if not settings.semantic_chunking or sum(len(units) for _, units in parents) > 512:
        return None
    # Admission is all-or-nothing before any paid call. No partially scored files.
    minimum = settings.semantic_min_chars
    eligible = [
        (i, section, units)
        for i, (section, units) in enumerate(parents)
        if len(units) >= 2 and units[-1].end - units[0].start >= 2 * minimum
    ]
    texts = []
    size = 0
    for _, section, units in eligible:
        for u in units:
            size += u.end - u.start
            if (
                len(texts) >= settings.semantic_max_units
                or size > settings.semantic_max_chars
            ):
                return None
            texts.append(section.text[u.start : u.end])
    if not texts:
        return None
    vectors = await encoder.embed_text(texts)
    if len(vectors) != len(texts):
        raise InvalidEmbeddingError("Unexpected semantic vector count")
    cuts = set()
    offset = 0
    for p, section, units in eligible:
        first = 0
        for i in range(1, len(units)):
            distance = _distance(vectors[offset + i - 1], vectors[offset + i])
            # Keep a heading attached to its first body sentence.
            heading = i == 1 and _HEADING.match(
                section.text[units[0].start : units[0].end]
            )
            # The minimum applies to each new parent, including the final tail.
            if (
                distance >= settings.semantic_distance
                and not heading
                and units[i - 1].end - units[first].start >= minimum
                and units[-1].end - units[i].start >= minimum
            ):
                cuts.add((p, i))
                first = i
        offset += len(units)
    return cuts


def _prepare(sections: list[Section]) -> list[tuple[Section, list[_Unit]]]:
    parents = []
    minimum = 0
    for section, units in _parents(sections):
        minimum += sum(1 for _ in _groups(units, _CHILD_TARGET))
        if minimum > 512:
            raise DocumentTooLarge
        parents.append((section, units))

    return parents


async def plan_chunks(sections: list[Section], encoder: Embedder | None) -> list[Piece]:
    # Punctuation-heavy documents can contain hundreds of thousands of units.
    parents = await asyncio.to_thread(_prepare, sections)
    cuts = None if encoder is None else await _boundaries(parents, encoder)
    version = "structure-v1" if cuts is None else "semantic-v1"
    chunks = []
    parent_index = 0
    for p, (section, units) in enumerate(parents):
        first = 0
        for end in range(1, len(units) + 1):
            if end < len(units) and (not cuts or (p, end) not in cuts):
                continue
            for group in _groups(units[first:end], _CHILD_TARGET):
                start, stop = group[0].start, group[-1].end
                chunks.append(
                    Piece(
                        section.text[start:stop],
                        section.page,
                        start,
                        parent_index,
                        version,
                    )
                )
                if len(chunks) > 512:
                    raise DocumentTooLarge
            first = end
            parent_index += 1
    return chunks
