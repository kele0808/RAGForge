"""Independent policy evidence lookup. Ordinary chat never determines legal scope."""

import re
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from rag.api.dependencies import get_session
from rag.api.errors import Problem
from rag.config import settings
from rag.retrieve.acl import bind_read_scope
from rag.retrieve.policy import PolicyEvidence, lookup_policy


async def require_policy_service() -> None:
    if not settings.policy_lookup_enabled or not settings.reviewed_only:
        raise HTTPException(404)


router = APIRouter(
    prefix="/policies",
    dependencies=[Depends(require_policy_service)],
    responses={404: {"model": Problem}},
)
Session = Annotated[AsyncSession, Depends(get_session)]


class PolicyQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_id: UUID
    business_date: date

    @field_validator("business_date", mode="before")
    @classmethod
    def exact_day(cls, value: object) -> str:
        if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value
        ):
            raise ValueError("Expected an explicit business day")
        return value


class PolicyReplay(PolicyQuery):
    batch: int = Field(strict=True, ge=1, le=2**63 - 1)


async def _resolve(
    request: Request, session: AsyncSession, data: PolicyQuery, batch: int | None
) -> PolicyEvidence:
    owner = request.state.user_id
    bind_read_scope(session, owner, has_history=False)
    result = await lookup_policy(
        session,
        owner=owner,
        scope_id=data.scope_id,
        business_date=data.business_date,
        batch=batch,
    )
    if result is None:
        raise HTTPException(404)
    return result


@router.post("/lookup")
async def lookup(
    request: Request, session: Session, data: PolicyQuery
) -> PolicyEvidence:
    return await _resolve(request, session, data, None)


@router.post("/replay")
async def replay(
    request: Request, session: Session, data: PolicyReplay
) -> PolicyEvidence:
    return await _resolve(request, session, data, data.batch)
