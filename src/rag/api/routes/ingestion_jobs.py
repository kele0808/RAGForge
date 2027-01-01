"""Owner-scoped ingestion receipts. Object references never appear in responses."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from rag.api.dependencies import get_session
from rag.api.errors import Problem
from rag.config import settings
from rag.store.receipts import accept_registration, read_receipt


async def require_storage() -> None:
    if not settings.ingestion_bucket:
        raise HTTPException(404)


router = APIRouter(
    prefix="/ingestion-jobs",
    dependencies=[Depends(require_storage)],
    responses={404: {"model": Problem}, 409: {"model": Problem}},
)
Session = Annotated[AsyncSession, Depends(get_session)]


class Receipt(BaseModel):
    job_id: UUID
    state: str
    document_id: UUID | None


async def _receipt(session: AsyncSession, job_id: UUID, *, cancel: bool) -> Receipt:
    row = await read_receipt(session, job_id, cancel=cancel)
    if row is None:
        raise HTTPException(404)
    receipt = Receipt.model_validate(row)
    if cancel and receipt.state != "cancelled":
        raise HTTPException(409)
    return receipt


@router.get("/{job_id}")
async def status(job_id: UUID, session: Session) -> Receipt:
    return await _receipt(session, job_id, cancel=False)


@router.delete("/{job_id}")
async def cancel(job_id: UUID, session: Session) -> Receipt:
    async with session.begin():
        return await _receipt(session, job_id, cancel=True)


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    registration_id: UUID


@router.post("", status_code=202)
async def submit(
    request: Request,
    data: Submission,
    session: Session,
    key: Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")],
) -> Receipt:
    if len(request.headers.getlist("idempotency-key")) != 1:
        raise HTTPException(422)
    async with session.begin():
        job = await accept_registration(
            session, request.state.user_id, data.registration_id, key
        )
        if job is None:
            raise HTTPException(404)
        return await _receipt(session, job, cancel=False)
