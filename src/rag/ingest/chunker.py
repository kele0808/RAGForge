from __future__ import annotations

import re

# Match ATX headings with one to six leading hashes.
_HEADING_RE = re.compile(r"^(#{1,6} .+)$", re.MULTILINE)
# English and Chinese sentence boundaries followed by whitespace.
_SENTENCE_END_RE = re.compile(r"(?<=[。！？.!?])\s+")


def split_markdown(
    text: str, *, max_chars: int = 800, overlapped_percent: float = 0
) -> list[str]:
    """Split Markdown by heading, packing sentences up to the character budget."""
    if not text.strip():
        return []
    if overlapped_percent < 0 or overlapped_percent > 100:
        raise ValueError(
            f"overlapped_percent must be between 0 and 100. got {overlapped_percent}"
        )
    sections = _split_by_heading(text)
    result: list[str] = []
    for section in sections:
        stripped = section.strip()
        if not stripped:
            continue
        if len(stripped) <= max_chars:
            result.append(stripped)
        else:
            result.extend(_split_by_section(stripped, max_chars))
    return _apply_overlap(result, overlapped_percent)


def _split_by_heading(text: str) -> list[str]:
    """Keep headings attached to their sections and preserve introductory text."""
    matches = list(_HEADING_RE.finditer(text))
    if not matches:
        return [text]
    sections: list[str] = []

    if matches[0].start() > 0:
        sections.append(text[: matches[0].start()])
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        sections.append(text[m.start() : end])
    return sections


def _split_by_section(text: str, max_chars: int) -> list[str]:
    """Pack complete sentences and hard-split only oversized ones."""
    parts = _SENTENCE_END_RE.split(text)

    chunks: list[str] = []
    current = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if len(part) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            for i in range(0, len(part), max_chars):
                chunks.append(part[i : i + max_chars])
            continue
        candidate = f"{current} {part}".strip() if current else part
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = part
    if current:
        chunks.append(current)
    return chunks


def _apply_overlap(chunks: list[str], overlapped_percent: float) -> list[str]:
    if overlapped_percent <= 0 or len(chunks) <= 1:
        return chunks
    out = [chunks[0]]
    for chunk in chunks[1:]:
        prefix = _overlap_prefix(out[-1], overlapped_percent)
        out.append(f"{prefix}{chunk}" if prefix else chunk)
    return out


def _overlap_prefix(prev: str, overlapped_percent: float) -> str:
    """Return the requested percentage of the preceding passage as a prefix."""
    if not prev:
        return ""
    start = int(len(prev) * (100 - overlapped_percent) / 100.0)
    return prev[start:]
