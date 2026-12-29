"""Run the existing graph without enabling free-text answers."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from rag.api.deps import GraphRunner, get_graph_runner
from rag.generate.rewrite import Conversation, Turn
from rag.types import Answer

router = APIRouter()


class ChatInput(Conversation):
    history: list[Turn] = Field(default_factory=list, max_length=20)


@router.post("/chat")
async def chat(
    request: Request,
    data: ChatInput,
    runner: Annotated[GraphRunner, Depends(get_graph_runner)],
) -> Answer:
    return await runner(
        user_id=request.state.user_id, question=data.question, history=data.history
    )
