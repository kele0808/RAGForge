"""Retrieval-only endpoint for authorized diagnostics and evaluation."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from rag.api.deps import get_retrieve_service
from rag.generate.rewrite import Text
from rag.retrieve.service import RetrieveService
from rag.types import ChunkHit, RetrieveRequest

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
    data: SearchInput,
    service: Annotated[RetrieveService, Depends(get_retrieve_service)],
) -> SearchResponse:
    query = RetrieveRequest(request.state.user_id, data.query, data.top_k)
    return SearchResponse(hits=await service.retrieve(query))
