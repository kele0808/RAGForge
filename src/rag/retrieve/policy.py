"""Resolve one governed schedule and its complete evidence in one SQL snapshot."""

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import BigInteger, cast, column, func, select, text, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.ext.asyncio import AsyncSession

from rag.retrieve.acl import visible_clause
from rag.store.models import Chunk, Document


@dataclass(frozen=True)
class PolicyQuote:
    chunk_id: UUID
    page: int | None
    chunk_index: int
    quote: str


@dataclass(frozen=True)
class PolicyEvidence:
    scope_id: UUID
    business_date: date
    batch: int
    starts_on: date
    ends_before: date | None
    document_id: UUID
    source: str
    evidence: list[PolicyQuote]


async def lookup_policy(
    session: AsyncSession,
    *,
    owner: str,
    scope_id: UUID,
    business_date: date,
    batch: int | None,
    whole_document: bool = False,
) -> PolicyEvidence | None:
    """Never rank or partially return publisher-selected atomic evidence."""
    term = func.public.resolve_policy(
        scope_id, business_date, cast(batch, BigInteger)
    ).table_valued("batch", "starts_on", "ends_before", "document_id", "evidence")
    proof = func.jsonb_array_elements(term.c.evidence).table_valued(
        column("value", JSONB), with_ordinality="ordinality"
    )
    expected = func.jsonb_array_length(term.c.evidence)
    digest = func.encode(func.sha256(func.convert_to(Chunk.content, "UTF8")), "hex")
    stmt = (
        select(
            term.c.batch,
            term.c.starts_on,
            term.c.ends_before,
            expected.label("required"),
            Chunk.document_id,
            Document.source,
            Chunk.id,
            Chunk.page,
            Chunk.chunk_index,
            Chunk.content,
        )
        .select_from(term)
        .join(proof, true())
        .join(Document, Document.id == term.c.document_id)
        .join(
            Chunk,
            (Chunk.document_id == Document.id)
            & (Chunk.id == cast(proof.c.value["id"].astext, PGUUID)),
        )
        .where(
            visible_clause(owner, session, policy_lookup=True),
            digest == proof.c.value["digest"].astext,
            proof.c.value.contains(
                func.jsonb_build_object(
                    "page", Chunk.page, "chunk_index", Chunk.chunk_index
                )
            ),
        )
        .order_by(proof.c.ordinality)
    )
    if whole_document:
        # Count the actual source in this same authorization snapshot. A signed
        # subset can be sufficient for a clause, never for an exhaustive list.
        count = (
            select(func.count())
            .select_from(Chunk)
            .where(Chunk.document_id == Document.id)
            .correlate(Document)
            .scalar_subquery()
        )
        stmt = stmt.where(
            count == expected, Chunk.chunk_index == proof.c.ordinality - 1
        )
    # Scope the additional RLS permission to this read transaction only.
    async with session.begin():
        await session.execute(text("SET LOCAL rag.evidence_access = 'lookup'"))
        rows = (await session.execute(stmt)).all()
    if not rows or len(rows) != rows[0].required:
        return None
    first = rows[0]
    return PolicyEvidence(
        scope_id,
        business_date,
        first.batch,
        first.starts_on,
        first.ends_before,
        first.document_id,
        first.source,
        [PolicyQuote(r.id, r.page, r.chunk_index, r.content) for r in rows],
    )
