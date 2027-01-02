from __future__ import annotations

from rag.domain import Answer
from rag.generate.answer import AnswerGenerator
from rag.qa.multi_turn import run_rag
from rag.retrieve.context import ContextReader
from rag.retrieve.service import RetrieveService


async def ask(
    question: str,
    *,
    user_id: str,
    retriever: RetrieveService,
    generator: AnswerGenerator,
    context_reader: ContextReader | None = None,
) -> Answer:
    """Share parent expansion and final disclosure checks with chat."""
    return await run_rag(
        user_id=user_id,
        question=question,
        retriever=retriever,
        generator=generator,
        context_reader=context_reader,
    )
