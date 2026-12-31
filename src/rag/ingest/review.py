"""Bind a review to both source bytes and the exact ordered parser output."""

import json
from hashlib import sha256

from rag.ingest.formats import Section

REVIEW_VERSION = "ragforge-review-v1"


def review_digest(source: str, raw: bytes, sections: list[Section]) -> str:
    """Use an unambiguous encoding, including page boundaries and null page IDs."""
    payload = [
        REVIEW_VERSION,
        source,
        sha256(raw).hexdigest(),
        [[section.page, section.text] for section in sections],
    ]
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()
