"""Shared identifier grammar. Changes require a new PostgreSQL index version."""

import re

# Use explicit ASCII boundaries so Chinese prose may touch a ticket directly.
_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_-])([A-Za-z]+-[0-9]+)(?![A-Za-z0-9_-]|[.][A-Za-z0-9])"
)


def identifiers(text: str) -> tuple[str, ...]:
    """Keep first occurrence order and preserve every digit, including leading zeros."""
    return tuple(dict.fromkeys(match.upper() for match in _TOKEN.findall(text)))


def targets(question: str, reference: str = "") -> tuple[str, ...]:
    """Explicit current identifiers take precedence over a previous topic."""
    return identifiers(question) or identifiers(reference)


def exact_identifier(text: str) -> str | None:
    match = _TOKEN.fullmatch(text.strip())
    return match[1].upper() if match else None


def has_broken_identifier(text: str, before: str, after: str) -> bool:
    """A stored match must have exactly the same span in its original context."""
    full = before + text + after
    for match in _TOKEN.finditer(text):
        joined = _TOKEN.match(full, len(before) + match.start())
        if not joined or joined.end() != len(before) + match.end():
            return True
    return False
