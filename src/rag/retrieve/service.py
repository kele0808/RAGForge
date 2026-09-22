from __future__ import annotations
import asyncio
from dataclasses import replace

from rag.config import settings
from rag.retrieve.fusion import rrf_fuse
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.vector import VectorSearcher
from rag.types import ChunkHit, RetrieveRequest
from rag.retrieve.rerank import Reranker


class RetrieveService:
    def __init__(
            self,
            lexical: LexicalSearcher,
            vector: VectorSearcher,
            reranker: Reranker,
            rrf_k: int = 60,
    ) -> None:
        self.lexical = lexical
        self.vector = vector
        self.reranker = reranker
        self.rrf_k = rrf_k

    async def retrieve(
            self,
            req: RetrieveRequest,
            *,
            recall_k: int = 50,
    ) -> list[ChunkHit]:
        if not req.user_id.strip():
            raise ValueError("user_id is required")
        lex_hits, vec_hits = await asyncio.gather(
            self.lexical.search(req.query, user_id=req.user_id, top_k=recall_k),
            self.vector.search(req.query, user_id=req.user_id,top_k=recall_k),
        )

        by_id: dict[str, ChunkHit] = {h.chunk_id: h for h in lex_hits}
        by_id.update({h.chunk_id: h for h in vec_hits})

        fused_ids = rrf_fuse(
            [
                [h.chunk_id for h in lex_hits],
                [h.chunk_id for h in vec_hits],
            ],
            k=self.rrf_k,
            top_k=settings.rerank_candidates,
        )
        fused = [replace(by_id[cid], score=score) for cid, score in fused_ids]
        reranked = await asyncio.to_thread(self.reranker.rerank, req.query, fused)
        return reranked[: req.top_k]
