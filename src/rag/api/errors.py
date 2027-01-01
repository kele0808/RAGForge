"""Translate service failures without serializing provider or database messages."""

from socket import gaierror

from asyncpg import PostgresError
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from openai import APIError, APITimeoutError
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from rag.generate.rewrite import InvalidRewriteError
from rag.ingest.formats import (
    DocumentTooLarge,
    EncryptedDocument,
    InvalidDocument,
    OCRRequired,
)
from rag.ingest.parser import ParserBusy
from rag.ingest.pipeline import ReviewRequired
from rag.providers.egress import EgressDenied
from rag.providers.embeddings import InvalidEmbeddingError
from rag.store.directory import InactivePrincipal
from rag.store.uploads import UploadConflict, UploadMismatch


class Problem(BaseModel):
    code: str
    request_id: str


def problem(status: int, code: str, request_id: str, **headers: str) -> JSONResponse:
    return JSONResponse(
        Problem(code=code, request_id=request_id).model_dump(),
        status_code=status,
        headers=headers,
    )


_ERRORS = {
    ReviewRequired: (403, "review_required"),
    InactivePrincipal: (403, "access_denied"),
    EgressDenied: (403, "model_egress_denied"),
    RequestValidationError: (422, "invalid_request"),
    UploadMismatch: (422, "idempotency_mismatch"),
    UploadConflict: (409, "upload_conflict"),
    InvalidDocument: (422, "invalid_document"),
    EncryptedDocument: (422, "encrypted_document"),
    OCRRequired: (422, "ocr_required"),
    ParserBusy: (503, "parser_busy"),
    DocumentTooLarge: (413, "payload_too_large"),
    SQLAlchemyError: (503, "database_unavailable"),
    PostgresError: (503, "database_unavailable"),
    ConnectionError: (503, "dependency_unavailable"),
    gaierror: (503, "dependency_unavailable"),
    InvalidEmbeddingError: (502, "invalid_embedding"),
    InvalidRewriteError: (502, "invalid_rewrite"),
    APIError: (502, "upstream_error"),
    APITimeoutError: (504, "upstream_timeout"),
    TimeoutError: (504, "timeout"),
}


async def _failure(request: Request, exc: Exception) -> JSONResponse:
    status, code = next(_ERRORS[t] for t in type(exc).__mro__ if t in _ERRORS)
    return problem(status, code, request.state.request_id)


async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
    # Multipart parsers and Starlette can include untrusted input in detail.
    code = {
        400: "bad_request",
        404: "not_found",
        409: "conflict",
        413: "payload_too_large",
        422: "invalid_request",
        503: "service_unavailable",
    }.get(exc.status_code, "http_error")
    return problem(
        exc.status_code, code, request.state.request_id, **(exc.headers or {})
    )


def register_errors(app: FastAPI) -> None:
    for error in _ERRORS:
        app.add_exception_handler(error, _failure)
    app.add_exception_handler(HTTPException, _http_error)
