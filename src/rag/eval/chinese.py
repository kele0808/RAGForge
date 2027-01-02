"""Paired offline measurements for the simple and Han-enhanced lexical paths."""

from math import ceil
from statistics import median
from time import perf_counter

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from rag.config import settings
from rag.domain import RetrieveRequest
from rag.eval.dataset import Dataset, EvaluationInputError
from rag.eval.metrics import CUTOFFS, aggregate, hit_at_k, score
from rag.eval.runner import CharacterEncoder, seed_dataset
from rag.retrieve.chinese import definition_term
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.service import RetrieveService
from rag.retrieve.vector import VectorSearcher


async def _index_sizes(session: AsyncSession) -> dict:
    return {
        "simple_index_bytes": await session.scalar(
            text("SELECT pg_relation_size('pg_temp.eval_simple')")
        ),
        "additional_index_bytes": await session.scalar(
            text("SELECT pg_relation_size('pg_temp.eval_pairs')")
        ),
    }


def _changes(before: list[dict], after: list[dict]) -> dict:
    """Report one-based fixture rows, never raw queries or retrieved text."""
    result = {}
    for k in CUTOFFS:
        metric = f"hit_at_{k}"
        delta = {"gained": [], "lost": []}
        for line, (old, new) in enumerate(zip(before, after, strict=True), 1):
            if new[metric] != old[metric]:
                delta["gained" if new[metric] > old[metric] else "lost"].append(line)
        result[str(k)] = delta
    return result


async def compare_chinese(
    session: AsyncSession, data: Dataset, *, definition_terms: bool = False
) -> dict:
    if (
        session.in_transaction()
        or not data.questions
        or settings.rerank_candidates < 10
    ):
        raise EvaluationInputError(
            "Require a fresh session, questions and ten candidates"
        )
    encoder = CharacterEncoder()
    result = {
        "dataset_sha256": data.digest,
        "n_questions": len(data.questions),
        "n_passages": len(data.passages),
        "rerank_candidates": settings.rerank_candidates,
        "recall_k": 50,
    }
    if definition_terms:
        result["eligible_definition_queries"] = sum(
            definition_term(q.question) is not None for q in data.questions
        )
    try:
        ids = await seed_dataset(session, data, "eval", encoder, han_bigrams=True)
        result.update(await _index_sizes(session))
        modes = (
            ("enhanced", "definition") if definition_terms else ("simple", "enhanced")
        )
        searchers = {
            mode: LexicalSearcher(
                session,
                stable_ties=True,
                han_bigrams=mode != "simple",
                definition_terms=mode == "definition",
            )
            for mode in modes
        }
        vector = VectorSearcher(session, encoder, stable_ties=True)
        rows = {mode: [] for mode in modes}
        timings = {mode: [] for mode in modes}
        hits = dict.fromkeys(modes, 0)
        for searcher in searchers.values():
            await searcher.search(data.questions[0].question, user_id="eval")

        for index, question in enumerate(data.questions):
            expected = {ids[c] for c in question.expected_chunk_ids}
            request = RetrieveRequest("eval", question.question, 10)
            # Alternate order to balance cache warmth. Time lexical calls only.
            for mode in modes if index % 2 == 0 else reversed(modes):
                lexical = searchers[mode]
                start = perf_counter()
                sparse = await lexical.search(request.query, user_id="eval", top_k=50)
                timings[mode].append((perf_counter() - start) * 1000)
                hits[mode] += hit_at_k(expected, [h.chunk_id for h in sparse], 50)
                service = RetrieveService(lexical, vector, None)
                hybrid = await service.retrieve(request, recall_k=50)
                rows[mode].append(score(expected, [h.chunk_id for h in hybrid]))
        for mode in modes:
            times = sorted(timings[mode])
            result[mode] = {
                "lexical_hit_at_50": hits[mode] / len(times),
                "lexical_median_ms": round(median(times), 3),
                "lexical_p95_ms": round(times[ceil(0.95 * len(times)) - 1], 3),
                "hybrid": aggregate(rows[mode]),
            }
        result["changes"] = _changes(rows[modes[0]], rows[modes[1]])
        return result
    finally:
        await session.rollback()
