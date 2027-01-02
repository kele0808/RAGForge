"""Offline paired perturbations. These measure sensitivity, not dialogue quality."""

from sqlalchemy.ext.asyncio import AsyncSession

from rag.config import settings
from rag.domain import RetrieveRequest
from rag.domain.identifiers import identifiers
from rag.eval.dataset import Dataset, EvaluationInputError
from rag.eval.metrics import hit_at_k
from rag.eval.runner import CharacterEncoder, seed_dataset
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.service import RetrieveService
from rag.retrieve.vector import VectorSearcher


def paired_views(question: str, previous: str) -> dict[str, tuple[str, str]]:
    """Force a wrong reference or withhold the first half of the question."""
    middle = len(question) // 2
    return {
        "distracting": (question, previous),
        "split": (question[middle:], question[:middle]),
    }


async def compare_views(session: AsyncSession, data: Dataset) -> dict:
    if (
        session.in_transaction()
        or len(data.questions) < 2
        or settings.rerank_candidates < 8
    ):
        raise EvaluationInputError(
            "Require a fresh session, multiple queries and eight candidates"
        )
    # With IDs present even the old-plan control would invoke exact routes.
    if any(len(q.question) < 2 or identifiers(q.question) for q in data.questions):
        raise EvaluationInputError(
            "Use non-identifier questions for this paired control"
        )
    encoder = CharacterEncoder()
    results = {}
    try:
        ids = await seed_dataset(session, data, "eval", encoder)
        service = RetrieveService(
            LexicalSearcher(session, stable_ties=True, definition_terms=False),
            VectorSearcher(session, encoder, stable_ties=True),
            None,
        )
        for i, q in enumerate(data.questions):
            expected = {ids[c] for c in q.expected_chunk_ids}
            views = paired_views(q.question, data.questions[i - 1].question)
            for kind, (current, reference) in views.items():
                joined = RetrieveRequest("eval", reference + "\n" + current)
                planned = RetrieveRequest("eval", current, reference=reference)
                before = [h.chunk_id for h in await service.retrieve(joined)]
                after = [h.chunk_id for h in await service.retrieve(planned)]
                for k in (1, 8):
                    row = results.setdefault(kind, {}).setdefault(
                        str(k),
                        dict.fromkeys(("joined", "planned", "gained", "lost"), 0),
                    )
                    old = hit_at_k(expected, before, k)
                    new = hit_at_k(expected, after, k)
                    row["joined"] += old
                    row["planned"] += new
                    row["gained"] += int(old < new)
                    row["lost"] += int(old > new)
    finally:
        await session.rollback()
    return {
        "dataset_sha256": data.digest,
        "questions_per_group": len(data.questions),
        "rerank_candidates": settings.rerank_candidates,
        "han_bigram_enabled": settings.han_bigram_enabled,
        **results,
    }
