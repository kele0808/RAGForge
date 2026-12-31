from __future__ import annotations

from rag.domain import Answer, RetrieveRequest
from rag.generate.answer import AnswerGenerator
from rag.retrieve.service import RetrieveService


async def ask(
    question: str,
    *,
    user_id: str,
    retriever: RetrieveService,
    generator: AnswerGenerator,
) -> Answer:
    """Retrieve as the authenticated user and bind only those hits."""
    hits = await retriever.retrieve(
        RetrieveRequest(user_id=user_id, query=question, top_k=8)
    )
    return await generator.generate(question, hits)
