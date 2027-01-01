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
from rag.retrieve.financial import FinancialEvidence, locate_disclosures
from rag.retrieve.manifest import PRODUCT
from rag.retrieve.policy import PolicyEvidence, lookup_policy
from rag.retrieve.shipping import MAX_PRODUCTS, ShippingResult, prohibitions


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
    request: Request,
    session: AsyncSession,
    data: PolicyQuery,
    batch: int | None,
    *,
    whole_document: bool = False,
) -> PolicyEvidence:
    owner = request.state.user_id
    bind_read_scope(session, owner, has_history=False)
    result = await lookup_policy(
        session,
        owner=owner,
        scope_id=data.scope_id,
        business_date=data.business_date,
        batch=batch,
        whole_document=whole_document,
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


class ShippingQuery(PolicyQuery):
    destination: str = Field(pattern=r"^[A-Z]{2}$")
    exclude: list[Annotated[str, Field(pattern=rf"^{PRODUCT}$")]] = Field(
        max_length=MAX_PRODUCTS
    )

    @field_validator("exclude")
    @classmethod
    def distinct_products(cls, items: list[str]) -> list[str]:
        if len(set(items)) != len(items):
            raise ValueError("Duplicate product")
        return items


@router.post("/shipping-prohibitions")
async def shipping_prohibitions(
    request: Request, session: Session, data: ShippingQuery
) -> ShippingResult:
    if settings.shipping_catalog_scopes.get(data.scope_id) != data.destination:
        raise HTTPException(404)
    policy = await _resolve(request, session, data, None, whole_document=True)
    result = prohibitions(policy, data.destination, set(data.exclude))
    if result is None:
        raise HTTPException(404)
    return result


FiscalYear = Annotated[int, Field(strict=True, ge=1000, le=9999)]


class FinancialQuery(PolicyQuery):
    product_id: str = Field(pattern=rf"^{PRODUCT}$")
    fiscal_years: tuple[FiscalYear, FiscalYear]

    @field_validator("fiscal_years")
    @classmethod
    def chronological(cls, years: tuple[int, int]) -> tuple[int, int]:
        if years[0] >= years[1]:
            raise ValueError("Expected two ascending fiscal years")
        return years


@router.post("/financial-evidence")
async def financial_evidence(
    request: Request, session: Session, data: FinancialQuery
) -> FinancialEvidence:
    if data.scope_id not in settings.financial_disclosure_scopes:
        raise HTTPException(404)
    policy = await _resolve(request, session, data, None, whole_document=True)
    result = locate_disclosures(policy, data.product_id, data.fiscal_years)
    if result is None:
        raise HTTPException(404)
    return result
