"""Offline retrieval over connection-local copies of the project's SQL schema."""

from hashlib import blake2b
from uuid import NAMESPACE_URL, uuid5

from openai import AsyncOpenAI
from sqlalchemy import func, text
from sqlalchemy.ext.asyncio import AsyncSession

from rag.config import settings
from rag.eval.dataset import Dataset, EvaluationInputError
from rag.eval.metrics import aggregate, score
from rag.ingest.embedder import Embedder
from rag.models.chunk import EMBEDDING_DIM, Chunk
from rag.models.document import Document
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.rerank import CrossEncoderReranker
from rag.retrieve.service import RetrievalTrace, RetrieveService
from rag.retrieve.vector import VectorSearcher
from rag.types import RetrieveRequest


class CharacterEncoder:
    """Offline proxy only. Count character unigrams and bigrams in fixed buckets."""

    async def embed_text(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t.casefold()) for t in texts]

    @staticmethod
    def _vector(value: str) -> list[float]:
        vector = [0.0] * EMBEDDING_DIM
        for size in (1, 2):
            for i in range(len(value) - size + 1):
                token = value[i : i + size].encode()
                bucket = (
                    int.from_bytes(blake2b(token, digest_size=8).digest())
                    % EMBEDDING_DIM
                )
                vector[bucket] += 1
        return vector


async def prepare_tables(session: AsyncSession) -> None:
    # Shadow both tables on the same connection. Never copy any application rows.
    await session.execute(text("SET LOCAL search_path = pg_temp, pg_catalog, public"))
    for table in ("documents", "chunks"):
        await session.execute(
            text(
                f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING DEFAULTS) ON COMMIT DROP"
            )
        )


async def index_lexical_tables(session: AsyncSession, *, han_bigrams: bool) -> None:
    # Explicit pg_temp references ensure DDL cannot fall through to public.
    await session.execute(
        text("CREATE INDEX eval_simple ON pg_temp.chunks USING gin(tsv)")
    )
    if han_bigrams:
        await session.execute(
            text("""
        CREATE INDEX eval_pairs ON pg_temp.chunks
        USING gin(public.rag_han_bigrams_v1(content))
    """)
        )
    await session.execute(text("ANALYZE pg_temp.chunks"))
    await session.execute(text("ANALYZE pg_temp.documents"))


async def seed_dataset(
    session, data, user_id, encoder, *, han_bigrams: bool | None = None
):
    await prepare_tables(session)
    vectors = await encoder.embed_text([p.content for p in data.passages])
    ids = {}
    for passage, vector in zip(data.passages, vectors, strict=True):
        key = uuid5(NAMESPACE_URL, "ragforge:eval:" + passage.chunk_id)
        ids[passage.chunk_id] = str(key)
        session.add(
            Document(id=key, source=passage.chunk_id, owner_id=user_id, status="ready")
        )
        session.add(
            Chunk(
                id=key,
                document_id=key,
                chunk_index=0,
                content=passage.content,
                tsv=func.to_tsvector("simple", passage.content),
                embedding=vector,
            )
        )
    await session.flush()
    await index_lexical_tables(
        session,
        han_bigrams=settings.han_bigram_enabled if han_bigrams is None else han_bigrams,
    )
    return ids


async def evaluate(
    session: AsyncSession,
    data: Dataset,
    *,
    user_id: str = "evaluator",
    top_k: int = 10,
    recall_k: int = 50,
    rerank: bool = False,
    openai: bool = False,
) -> dict:
    """Require an unused dedicated session. Roll back even after successful scoring."""
    if not user_id.strip() or not 10 <= top_k <= min(
        recall_k, settings.rerank_candidates
    ):
        raise EvaluationInputError(
            "Require a user and 10 <= top_k <= both candidate budgets"
        )
    if openai and not settings.openai_api_key.strip():
        raise EvaluationInputError("OPENAI_API_KEY required for --openai")
    if openai and (
        settings.embedding_model != "text-embedding-3-small"
        or settings.embedding_dim != EMBEDDING_DIM
    ):
        raise EvaluationInputError("Unsupported production embedding configuration")
    if openai and "evaluation" not in settings.model_egress_allowed:
        raise EvaluationInputError("MODEL_EGRESS_ALLOWED must include evaluation")
    if session.in_transaction():
        raise EvaluationInputError("Evaluation requires its own session")
    client = (
        AsyncOpenAI(api_key=settings.openai_api_key, max_retries=0) if openai else None
    )
    rows = []
    fallbacks = 0
    try:
        encoder = (
            Embedder(
                client, settings.embedding_model, EMBEDDING_DIM, purpose="evaluation"
            )
            if client is not None
            else CharacterEncoder()
        )
        ids = await seed_dataset(session, data, user_id, encoder)
        ranker = CrossEncoderReranker(settings.rerank_model) if rerank else None
        service = RetrieveService(
            LexicalSearcher(session, stable_ties=True),
            VectorSearcher(session, encoder, stable_ties=True),
            ranker,
        )
        for question in data.questions:
            trace = RetrievalTrace()
            hits = await service.retrieve(
                RetrieveRequest(user_id, question.question, top_k),
                recall_k=recall_k,
                trace=trace,
            )
            fallbacks += int(trace.fallback_reason is not None)
            rows.append(
                score(
                    {ids[c] for c in question.expected_chunk_ids},
                    [h.chunk_id for h in hits],
                )
            )
    finally:
        try:
            await session.rollback()
        finally:
            if client is not None:
                await client.close()
    return {
        "dataset_sha256": data.digest,
        "embedding_model": settings.embedding_model
        if openai
        else "char-1-2-blake2b-v1",
        "rerank_model": settings.rerank_model if rerank else "disabled",
        "rerank_candidates": settings.rerank_candidates,
        "han_bigram_enabled": settings.han_bigram_enabled,
        "recall_k": recall_k,
        "top_k": top_k,
        "n_questions": len(rows),
        "n_passages": len(data.passages),
        **aggregate(rows),
        "fallback_count": fallbacks,
    }
