"""Synchronous document upload and owner-only soft deletion."""

import re
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Request,
    Response,
)
from pydantic import BaseModel
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as FormError

from rag.api.deps import get_pipeline, get_session
from rag.api.errors import Problem
from rag.ingest.parser import SUPPORTED, file_limit
from rag.ingest.pipeline import IngestPipeline
from rag.store.repository import Repository

router = APIRouter()


class DocumentResponse(BaseModel):
    document_id: UUID
    status: Literal["ready", "pending", "failed"]
    chunk_count: int


_UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "additionalProperties": False,
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}


async def _read_document(request: Request) -> tuple[str, bytes]:
    # A multipart parser may return the last completed part of a truncated body.
    media, options = parse_options_header(request.headers.get("content-type", ""))
    boundary = options.get(b"boundary")
    if media != b"multipart/form-data" or not boundary or len(boundary) > 70:
        raise HTTPException(400)
    body = await request.body()
    if not body.rstrip(b"\r\n").endswith(b"--" + boundary + b"--"):
        raise HTTPException(400)
    try:
        form = await request.form(max_files=1, max_fields=0)
    except (FormError, MultipartParseError):
        raise HTTPException(422) from None
    try:
        file = form.get("file")
        if not isinstance(file, UploadFile) or len(form.multi_items()) != 1:
            raise HTTPException(422)
        name = file.filename or ""
        suffix = Path(name).suffix.lower()
        if (
            suffix not in SUPPORTED
            or not Path(name).stem.strip()
            or len(name.encode()) > 255
            or re.search(r"[\\/:\x00-\x1f\x7f]", name)
        ):
            raise HTTPException(400)
        limit = file_limit(suffix)
        if file.size is not None and file.size > limit:
            raise HTTPException(413)
        raw = await file.read(limit + 1)
        if len(raw) > limit:
            raise HTTPException(413)
        return name, raw
    finally:
        await form.close()


@router.post(
    "/documents",
    status_code=201,
    openapi_extra=_UPLOAD_BODY,
    responses={409: {"model": Problem}},
)
async def upload_document(
    request: Request,
    key: Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")],
    pipeline: Annotated[IngestPipeline, Depends(get_pipeline)],
) -> DocumentResponse:
    if len(request.headers.getlist("idempotency-key")) != 1:
        raise HTTPException(422)
    name, raw = await _read_document(request)
    result = await pipeline.ingest_upload(
        raw, source=name, owner_id=request.state.user_id, key=key
    )
    return DocumentResponse(
        document_id=result.document_id, status="ready", chunk_count=result.chunk_count
    )


@router.delete("/documents/{id}", status_code=204, responses={404: {"model": Problem}})
async def delete_document(
    id: UUID, request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> Response:
    if not await Repository(session).soft_delete(id, owner_id=request.state.user_id):
        raise HTTPException(404)
    return Response(status_code=204)
