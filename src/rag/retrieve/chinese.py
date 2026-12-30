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
