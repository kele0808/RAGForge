"""Paired offline measurement over the same child ranking and source labels."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from rag.config import settings
from rag.eval.runner import CharacterEncoder, index_lexical_tables, prepare_tables
from rag.generate.context import pack_context
from rag.ingest.formats import Section
from rag.ingest.hierarchy import plan_chunks
from rag.models.chunk import Chunk
from rag.models.document import Document
from rag.retrieve.context import ContextReader
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.service import RetrieveService
from rag.retrieve.vector import VectorSearcher
from rag.types import ChunkHit, RetrieveRequest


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


async def benchmark(
    session: AsyncSession,
    texts: list[str],
    cases: list[tuple[str, Span]],
    *,
    top_k: int = 8,
) -> dict:
    """Report paired changes, including regressions from whole-parent admission."""
    if (
        session.in_transaction()
        or not cases
        or not 1 <= top_k <= settings.rerank_candidates
    ):
        raise ValueError("Require a fresh session, valid candidate budget and labels")
    encoder = CharacterEncoder()
    counts = {"child": 0, "parent": 0}
    sizes = {"child": 0, "parent": 0}
    gained = lost = 0
    try:
        await prepare_tables(session)
        offsets, semantic_docs = await _index(session, texts, encoder)
        service = RetrieveService(
            LexicalSearcher(session, stable_ties=True),
            VectorSearcher(session, encoder, stable_ties=True),
            None,
        )
        reader = ContextReader(session)
        for query, label in cases:
            target = Span(str(_document(label.source)), label.start, label.end)
            hits = await service.retrieve(RetrieveRequest("eval", query, top_k))
            outcomes = {}
            for name, groups in (
                ("child", [[h] for h in hits]),
                ("parent", await reader.expand(hits, user_id="eval")),
            ):
                packed = pack_context(query, groups)
                found = packed is not None and covered(target, packed.chunks, offsets)
                outcomes[name] = found
                counts[name] += int(found)
                sizes[name] += packed.input_bytes if packed else 0
            gained += int(outcomes["parent"] and not outcomes["child"])
            lost += int(outcomes["child"] and not outcomes["parent"])
    finally:
        await session.rollback()
    return {
        "questions": len(cases),
        "chunks": len(offsets),
        "top_k": top_k,
        "budget": settings.context_max_bytes,
        "semantic_enabled": settings.semantic_chunking,
        "semantic_docs": semantic_docs,
        "semantic_min_chars": settings.semantic_min_chars,
        "semantic_distance": settings.semantic_distance,
        "rerank_candidates": settings.rerank_candidates,
        "han_bigram_enabled": settings.han_bigram_enabled,
        "child_hits": counts["child"],
        "parent_hits": counts["parent"],
        "gained": gained,
        "lost": lost,
        "child_mean_bytes": round(sizes["child"] / len(cases)),
        "parent_mean_bytes": round(sizes["parent"] / len(cases)),
    }
