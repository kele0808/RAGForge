"""ACL-scoped hybrid retrieval with bounded, best-effort reranking."""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from threading import BoundedSemaphore, Lock
from time import monotonic
from typing import Protocol, runtime_checkable

from rag.config import settings
from rag.domain import ChunkHit, RetrieveRequest
from rag.retrieve.fusion import rrf_fuse
from rag.retrieve.planning import Route, plan_query, prioritize_targets
from rag.retrieve.rerank import Reranker

logger = logging.getLogger(__name__)


class Searcher(Protocol):
    async def search(
        self, query: str, *, user_id: str, top_k: int
    ) -> list[ChunkHit]: ...


@runtime_checkable
class BatchSearcher(Protocol):
    async def search_many(
        self, routes: tuple[Route, ...], *, user_id: str
    ) -> list[list[ChunkHit]]: ...


@dataclass
class RetrievalTrace:
    """One caller-owned record per retrieval. Never retain queries or passages."""

    fallback_reason: str | None = None
    lexical_routes: int = 0
    vector_routes: int = 0
    target_count: int = 0
    elapsed_ms: float = 0
    rerank: str = "skipped"
    lexical_hits: int = 0
    vector_hits: int = 0
    short_routes: int = 0
    fused_hits: int = 0
    distinct_passages: int = 0


class _RerankPool:
    """A process-wide limit shared by request-scoped retrieval services."""

    def __init__(self, limit: int) -> None:
        self._slots = BoundedSemaphore(limit)
        self._executor = ThreadPoolExecutor(
            max_workers=limit, thread_name_prefix="rerank"
        )

    async def run(
        self,
        ranker: Reranker,
        query: str,
        hits: list[ChunkHit],
        trace: RetrievalTrace | None = None,
    ) -> list[ChunkHit]:
        if not self._slots.acquire(blocking=False):
            if trace is not None:
                trace.fallback_reason = "capacity"
            logger.warning("Rerank capacity exhausted, falling back to RRF")
            return hits
        try:
            job = self._executor.submit(ranker.rerank, query, hits.copy())
        except BaseException:
            self._slots.release()
            raise

        # Cancelling the asyncio waiter cannot stop a running native inference.
        # Release only when the underlying job finishes or never starts.
        job.add_done_callback(lambda _: self._slots.release())
        return await asyncio.wait_for(
            asyncio.wrap_future(job), settings.rerank_timeout_seconds
        )


_pool: _RerankPool | None = None
_pool_lock = Lock()


def _rerank_pool() -> _RerankPool:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = _RerankPool(settings.rerank_max_concurrency)
        return _pool


class RetrieveService:
    def __init__(
        self,
        lexical: Searcher,
        vector: Searcher,
        reranker: Reranker | None,
        rrf_k: int = 60,
        *,
        request_trace: RetrievalTrace | None = None,
    ) -> None:
        self.request_trace = request_trace
        self.lexical = lexical
        self.vector = vector
        self.reranker = reranker
        self.rrf_k = rrf_k

    async def retrieve(
        self,
        req: RetrieveRequest,
        *,
        recall_k: int = 50,
        trace: RetrievalTrace | None = None,
    ) -> list[ChunkHit]:
        trace = trace or self.request_trace
        start = monotonic()
        try:
            return await self._retrieve(req, recall_k, trace)
        finally:
            if trace is not None:
                trace.elapsed_ms = (monotonic() - start) * 1000

    async def _retrieve(
        self, req: RetrieveRequest, recall_k: int, trace: RetrievalTrace | None
    ) -> list[ChunkHit]:
        if trace is not None:
            trace.distinct_passages = 0
            trace.rerank = "skipped"
            trace.lexical_hits = trace.vector_hits = trace.fused_hits = (
                trace.short_routes
            ) = 0
            trace.fallback_reason = None
            trace.lexical_routes = trace.vector_routes = trace.target_count = 0
        if not req.user_id.strip():
            raise ValueError("user_id is required")
        if req.top_k <= 0 or recall_k <= 0:
            return []

        plan = plan_query(req, recall_k)
        if trace is not None:
            trace.lexical_routes = len(plan.lexical)
            trace.vector_routes = len(plan.vector)
            trace.target_count = len(plan.targets)

        async def search(
            searcher: Searcher, routes: tuple[Route, ...]
        ) -> list[ChunkHit]:
            if len(routes) > 1 and isinstance(searcher, BatchSearcher):
                lists = await searcher.search_many(routes, user_id=req.user_id)
            else:
                lists = [
                    await searcher.search(
                        route.text, user_id=req.user_id, top_k=route.limit
                    )
                    for route in routes
                ]
            if trace is not None and searcher is self.vector:
                trace.short_routes = sum(
                    len(group) < route.limit
                    for group, route in zip(lists, routes, strict=True)
                )
            # Collapse variations into a single ballot per modality. An extra
            # lexical probe must not increase its weight against vector search.
            if len(lists) == 1:
                return lists[0]
            by_id = {h.chunk_id: h for hits in lists for h in hits}
            order = rrf_fuse(
                [[h.chunk_id for h in hits] for hits in lists],
                k=self.rrf_k,
                top_k=recall_k,
            )
            return [by_id[key] for key, _ in order]

        # SQLAlchemy forbids concurrent tasks on the same AsyncSession.
        session = getattr(self.lexical, "session", None)
        if session is not None and session is getattr(self.vector, "session", None):
            lex_hits = await search(self.lexical, plan.lexical)
            vec_hits = await search(self.vector, plan.vector)
        else:
            tasks = [
                asyncio.create_task(search(self.lexical, plan.lexical)),
                asyncio.create_task(search(self.vector, plan.vector)),
            ]
            try:
                lex_hits, vec_hits = await asyncio.gather(*tasks)
            except BaseException:
                # Drain both before the caller closes request-scoped sessions.
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                raise

        by_id = {hit.chunk_id: hit for hit in lex_hits + vec_hits}
        fused_ids = rrf_fuse(
            [[hit.chunk_id for hit in hits] for hits in (lex_hits, vec_hits)],
            k=self.rrf_k,
            top_k=len(by_id),
        )
        fused = [replace(by_id[cid], score=score) for cid, score in fused_ids]
        fused = prioritize_targets(
            fused, plan.targets, min(recall_k, settings.rerank_candidates)
        )
        if trace is not None:
            trace.lexical_hits = len(lex_hits)
            trace.vector_hits = len(vec_hits)
            trace.fused_hits = len(fused)
            trace.distinct_passages = len({hit.content for hit in fused})
        if len(fused) < 2 or self.reranker is None:
            return prioritize_targets(fused, plan.targets, req.top_k)

        try:
            if trace is not None:
                trace.rerank = "started"
            ranked = await _rerank_pool().run(
                self.reranker, plan.resolved, fused, trace
            )
        except Exception as exc:  # noqa: BLE001 - any optional backend may fail
            if trace is not None:
                trace.fallback_reason = (
                    "timeout" if isinstance(exc, TimeoutError) else "error"
                )
            # Backend messages can contain private query or passage text.
            logger.warning(
                "Rerank failed (%s), falling back to RRF", type(exc).__name__
            )
            ranked = fused
        if trace is not None:
            trace.rerank = trace.fallback_reason or "success"
        return prioritize_targets(ranked, plan.targets, req.top_k)
