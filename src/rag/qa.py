from __future__ import annotations


from rag.generate.answer import AnswerGenerator
from rag.retrieve.service import RetrieveService
from rag.types import RetrieveRequest
async def ask(
        question: str,
        *,
        user_id: str,
        retriever: RetrieveService,
        generator: AnswerGenerator,
) -> str:
    hits = await retriever.retrieve(
        RetrieveRequest(user_id=user_id, query=question, top_k=8)
    )
    return await generator.generate(question, hits)