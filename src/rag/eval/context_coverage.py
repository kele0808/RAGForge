"""Paired offline measurement over the same child ranking and source labels."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from rag.config import settings
from rag.domain import ChunkHit, RetrieveRequest
from rag.eval.runner import CharacterEncoder, index_lexical_tables, prepare_tables
from rag.generate.context import PackedContext, pack_context
from rag.ingest.formats import Section
from rag.ingest.hierarchy import plan_chunks
from rag.retrieve.context import ContextReader
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.service import RetrieveService
from rag.retrieve.vector import VectorSearcher
from rag.store.models import Chunk, Document


@dataclass(frozen=True)
class Span:
    source: str
    start: int
    end: int


def covered(target: Span, hits: Sequence[ChunkHit], offsets: dict[str, int]) -> bool:
    return any(
        hit.document_id == target.source
        and offsets[hit.chunk_id]
        <= target.start
        < target.end
        <= offsets[hit.chunk_id] + len(hit.content)
        for hit in hits
    )


def _document(index: str):
    return uuid5(NAMESPACE_URL, "ragforge:context:" + index)


async def _index(session, texts, encoder):
    offsets = {}
    semantic_docs = 0
    for i, text in enumerate(texts):
        doc_id = _document(str(i))
        session.add(Document(id=doc_id, source=str(i), owner_id="eval", status="ready"))
        pieces = await plan_chunks([Section(text)], encoder)
        semantic_docs += int(any(p.version == "semantic-v1" for p in pieces))
        vectors = await encoder.embed_text([p.content for p in pieces])
        for j, (piece, vector) in enumerate(zip(pieces, vectors, strict=True)):
            key = uuid5(doc_id, str(j))
            offsets[str(key)] = piece.start
            session.add(
                Chunk(
                    id=key,
                    document_id=doc_id,
                    content=piece.content,
                    chunk_index=j,
                    embedding=vector,
                    tsv=func.to_tsvector("simple", piece.content),
                    parent_index=piece.parent_index,
                    section_start=piece.start,
                    split_version=piece.version,
                )
            )
    await session.flush()
    await index_lexical_tables(session, han_bigrams=settings.han_bigram_enabled)
    return offsets, semantic_docs


@dataclass
class _Budget:
    limit: int
    sizes: list[int] = field(default_factory=list)
    hits: int = 0
    gained: int = 0
    lost: int = 0

    def observe(
        self,
        packed: PackedContext | None,
        target: Span,
        offsets: dict[str, int],
        baseline: bool | None = None,
    ) -> bool:
        found = packed is not None and covered(target, packed.chunks, offsets)
        self.sizes.append(packed.input_bytes if packed else 0)
        self.hits += found
        if baseline is not None:
            self.gained += found and not baseline
            self.lost += baseline and not found
        return found

    def report(self) -> dict[str, int]:
        # Nearest-rank P95. Empty packs are zero, not missing observations.
        count = len(self.sizes)
        return {
            "budget": self.limit,
            "hits": self.hits,
            "gained": self.gained,
            "lost": self.lost,
            "empty": self.sizes.count(0),
            "mean_bytes": round(sum(self.sizes) / count),
            "p95_bytes": sorted(self.sizes)[(95 * count - 1) // 100],
        }


async def benchmark(
    session: AsyncSession,
    texts: list[str],
    cases: list[tuple[str, Span]],
    *,
    top_k: int = 8,
    budgets: tuple[int, ...] = (),
) -> dict:
    """Report paired changes, including regressions from whole-parent admission."""
    if (
        session.in_transaction()
        or not cases
        or not 1 <= top_k <= settings.rerank_candidates
    ):
        raise ValueError("Require a fresh session, valid candidate budget and labels")
    baseline_limit = settings.context_max_bytes
    if (
        len(budgets) > 16
        or any(type(limit) is not int or limit < 1 for limit in budgets)
        or len(set(budgets)) != len(budgets)
        or baseline_limit in budgets
    ):
        raise ValueError("Expected up to 16 distinct positive alternative budgets")
    alternatives = [_Budget(limit) for limit in budgets]
    baseline = _Budget(baseline_limit)
    encoder = CharacterEncoder()
    child = _Budget(baseline_limit)
    try:
        await prepare_tables(session)
        offsets, semantic_docs = await _index(session, texts, encoder)
        service = RetrieveService(
            LexicalSearcher(session, stable_ties=True, definition_terms=False),
            VectorSearcher(session, encoder, stable_ties=True),
            None,
        )
        reader = ContextReader(session)
        for query, label in cases:
            target = Span(str(_document(label.source)), label.start, label.end)
            hits = await service.retrieve(RetrieveRequest("eval", query, top_k))
            parents = await reader.expand(hits, user_id="eval")
            # Compare default parents with children, then every alternative
            # with those same default parents. Never rerun retrieval.
            children = pack_context(
                query, [[h] for h in hits], max_bytes=baseline_limit
            )
            child_hit = child.observe(children, target, offsets)
            packed = pack_context(query, parents, max_bytes=baseline_limit)
            parent_hit = baseline.observe(packed, target, offsets, child_hit)
            for trial in alternatives:
                candidate = pack_context(query, parents, max_bytes=trial.limit)
                trial.observe(candidate, target, offsets, parent_hit)
    finally:
        await session.rollback()
    parent_stats = baseline.report()
    return {
        "questions": len(cases),
        "chunks": len(offsets),
        "top_k": top_k,
        "budget": baseline_limit,
        **(
            {
                "parent_budgets": [trial.report() for trial in alternatives],
                "parent_p95_bytes": parent_stats["p95_bytes"],
                "parent_empty": parent_stats["empty"],
                "context_repack_targets": settings.context_repack_targets,
            }
            if alternatives
            else {}
        ),
        "semantic_enabled": settings.semantic_chunking,
        "semantic_docs": semantic_docs,
        "semantic_min_chars": settings.semantic_min_chars,
        "semantic_distance": settings.semantic_distance,
        "rerank_candidates": settings.rerank_candidates,
        "han_bigram_enabled": settings.han_bigram_enabled,
        "child_hits": child.hits,
        "parent_hits": baseline.hits,
        "gained": baseline.gained,
        "lost": baseline.lost,
        "child_mean_bytes": child.report()["mean_bytes"],
        "parent_mean_bytes": parent_stats["mean_bytes"],
    }
