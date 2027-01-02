"""Bound query expansion while matching the grammar frozen in migration 0008."""

import re

_PAIR = re.compile(r"(?=([㐀-䶿一-鿿]{2}))")
_MAX_PAIRS = 32


def han_bigrams(query: str) -> tuple[str, ...]:
    """Sample distinct pairs in encounter order, retaining both query ends."""
    pairs = tuple(dict.fromkeys(_PAIR.findall(query)))
    if len(pairs) <= _MAX_PAIRS:
        return pairs
    return tuple(
        pairs[i * (len(pairs) - 1) // (_MAX_PAIRS - 1)] for i in range(_MAX_PAIRS)
    )


# Narrow grammar keeps tsquery operators, model numbers with hyphens, and
# multiline historical questions out of the prefix branch.
_DEFINITION = re.compile(r"[ \t]*([A-Za-z][A-Za-z0-9]{2,63})[ \t]*是什么[?？]?[ \t]*")


def definition_term(query: str) -> str | None:
    """Recognize a single ASCII headword followed by a generic definition request."""
    match = _DEFINITION.fullmatch(query)
    return match[1].lower() if match else None
