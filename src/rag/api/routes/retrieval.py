"""Retrieval-only endpoint for authorized diagnostics and evaluation."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from rag.api.dependencies import get_retrieve_service, get_session
from rag.domain import ChunkHit, RetrieveRequest
from rag.generate.rewrite import Text
from rag.retrieve.acl import bind_read_scope
from rag.retrieve.context import ContextReader
from rag.retrieve.service import RetrieveService

router = APIRouter()


class SearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: Text
    top_k: int = Field(default=8, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def postgres_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Invalid database text")
        return value


class SearchResponse(BaseModel):
    hits: list[ChunkHit]


@router.post("/retrieve")
async def retrieve(
    request: Request,
    response: Response,
    data: SearchInput,
    service: Annotated[RetrieveService, Depends(get_retrieve_service)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> SearchResponse:
    response.headers["X-Retrieval-Scope"] = bind_read_scope(
        session, request.state.user_id, has_history=False
    )
    query = RetrieveRequest(request.state.user_id, data.query, data.top_k)
    hits = await service.retrieve(query)
    if not await ContextReader(session).matches_snapshot(hits, user_id=query.user_id):
        request.state.outcome = "snapshot_changed"
        return SearchResponse(hits=[])
    request.state.outcome = "hits" if hits else "empty"
    return SearchResponse(hits=hits)
