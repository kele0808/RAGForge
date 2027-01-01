"""Locate financial inputs without converting disclosure strings into numbers."""

import re
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from rag.retrieve.manifest import PRODUCT, SourceLine, manifest_lines
from rag.retrieve.policy import PolicyEvidence

_AMOUNT = r"-?(?:0|[1-9][0-9]{0,23})(?:\.[0-9]{1,12})?"
_DISCLOSURE = re.compile(
    rf"产品 (?P<product>{PRODUCT}) (?P<year>[0-9]{{4}}) 财年收入 "
    rf"(?P<revenue>{_AMOUNT}) (?P<unit>元|万元|亿元)，营业成本 "
    rf"(?P<cost>{_AMOUNT}) (?P<cost_unit>元|万元|亿元)。"
)


@dataclass(frozen=True)
class Span:
    start: int
    end: int


@dataclass(frozen=True)
class InputLocation:
    amount: Span
    unit: Span


@dataclass(frozen=True)
class Disclosure(SourceLine):
    revenue: InputLocation
    operating_cost: InputLocation


@dataclass(frozen=True)
class FinancialEvidence:
    scope_id: UUID
    business_date: date
    batch: int
    document_id: UUID
    header: SourceLine
    evidence: list[Disclosure]


def locate_disclosures(
    policy: PolicyEvidence, product: str, years: tuple[int, int]
) -> FinancialEvidence | None:
    """Reject extraneous notes rather than detaching them from the disclosure."""
    lines = iter(manifest_lines(policy))
    header = next(lines, None)
    if not header or header.quote != f"财务披露/v1 {policy.scope_id} 合并口径":
        return None
    evidence = []
    unit = None
    for year in years:
        line = next(lines, None)
        if not line:
            return None
        row = _DISCLOSURE.fullmatch(line.quote)
        if not row or row["product"] != product or row["year"] != str(year):
            return None
        unit = unit or row["unit"]
        if row["unit"] != unit or row["cost_unit"] != unit:
            return None
        # Match positions distinguish identical amounts or unit names in one quote.
        evidence.append(
            Disclosure(
                line.chunk_id,
                line.page,
                line.chunk_index,
                line.start,
                line.end,
                line.quote,
                InputLocation(Span(*row.span("revenue")), Span(*row.span("unit"))),
                InputLocation(Span(*row.span("cost")), Span(*row.span("cost_unit"))),
            )
        )
    if next(lines, None) is not None:
        return None
    return FinancialEvidence(
        policy.scope_id,
        policy.business_date,
        policy.batch,
        policy.document_id,
        header,
        evidence,
    )
