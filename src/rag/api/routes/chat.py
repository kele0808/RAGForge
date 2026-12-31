"""Run the existing graph without enabling free-text answers."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from rag.api.dependencies import GraphRunner, get_graph_runner, get_session
from rag.domain import Answer
from rag.generate.rewrite import Conversation, Turn
from rag.retrieve.acl import bind_read_scope

router = APIRouter()


class ChatInput(Conversation):
    history: list[Turn] = Field(default_factory=list, max_length=20)


@router.post("/chat")
async def chat(
    request: Request,
    response: Response,
    data: ChatInput,
    session: Annotated[AsyncSession, Depends(get_session)],
    runner: Annotated[GraphRunner, Depends(get_graph_runner)],
) -> Answer:
    response.headers["X-Retrieval-Scope"] = bind_read_scope(
        session, request.state.user_id, has_history=bool(data.history)
    )
    answer = await runner(
        user_id=request.state.user_id, question=data.question, history=data.history
    )
    request.state.outcome = answer.status.value
    return answer
