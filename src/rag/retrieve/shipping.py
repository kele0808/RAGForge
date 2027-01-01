"""Evaluate a publisher's complete, versioned shipping manifest without inference."""

import re
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from rag.retrieve.manifest import PRODUCT, SourceLine, manifest_lines
from rag.retrieve.policy import PolicyEvidence

MAX_PRODUCTS = 128

_ROW = re.compile(rf"({PRODUCT}) ([A-Z]{{2}}) (禁运|可寄|可寄但不可当日达)")


@dataclass(frozen=True)
class ShippingMatch(SourceLine):
    product_id: str


@dataclass(frozen=True)
class ShippingResult:
    scope_id: UUID
    business_date: date
    batch: int
    document_id: UUID
    destination: str
    checked_count: int
    matches: list[ShippingMatch]


def prohibitions(
    policy: PolicyEvidence, destination: str, exclude: set[str]
) -> ShippingResult | None:
    """Parse the entire reviewed manifest, including excluded products."""
    expected = None
    seen: set[str] = set()
    matches = []
    for source in manifest_lines(policy):
        line = source.quote
        if expected is None:
            header = re.fullmatch(
                rf"配送目录/v1 {policy.scope_id} {destination} ([1-9][0-9]{{0,2}})",
                line,
            )
            if not header or int(header[1]) > MAX_PRODUCTS:
                return None
            expected = int(header[1])
            continue
        row = _ROW.fullmatch(line)
        if not row or row[2] != destination or row[1] in seen or len(seen) >= expected:
            return None
        product = row[1]
        seen.add(product)
        if product not in exclude and row[3] == "禁运":
            matches.append(
                ShippingMatch(
                    source.chunk_id,
                    source.page,
                    source.chunk_index,
                    source.start,
                    source.end,
                    line,
                    product,
                )
            )
    # An unknown exclusion or empty evaluation domain cannot certify an empty answer.
    if len(seen) != expected or not exclude < seen:
        return None
    return ShippingResult(
        policy.scope_id,
        policy.business_date,
        policy.batch,
        policy.document_id,
        destination,
        len(seen) - len(exclude),
        matches,
    )
