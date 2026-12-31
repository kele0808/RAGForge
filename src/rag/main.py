"""ASGI entry point. Run behind a trusted gateway with --no-proxy-headers."""

import asyncio
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import APIKeyHeader
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from rag.api.boundary import GatewayBoundary
from rag.api.chat import router as chat_router
from rag.api.deps import authenticate_principal, get_session, lifespan
from rag.api.errors import Problem, register_errors
from rag.api.ingest import router as ingest_router
from rag.api.retrieve import router as retrieve_router


async def health() -> dict[str, str]:
    return {"status": "ok"}


async def ready(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, str]:
    try:
        async with asyncio.timeout(2):
            await session.execute(text("SELECT 1"))
    except (TimeoutError, OSError) as exc:
        raise HTTPException(503) from exc
    return {"status": "ok"}


def create_app() -> FastAPI:
    app = FastAPI(title="RAGForge", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(GatewayBoundary)
    register_errors(app)
    app.add_api_route("/health", health, methods=["GET"])
    app.add_api_route(
        "/ready", ready, methods=["GET"], responses={503: {"model": Problem}}
    )
    # Document the same gateway header enforced before parsing by middleware.
    identity = APIKeyHeader(
        name="X-Authenticated-User",
        scheme_name="GatewayIdentity",
        description="Set only by the authenticating private gateway.",
    )
    errors = {
        status: {"model": Problem}
        for status in (400, 401, 403, 413, 422, 429, 500, 502, 503, 504)
    }
    for router in (ingest_router, retrieve_router, chat_router):
        app.include_router(
            router,
            dependencies=[Depends(identity), Depends(authenticate_principal)],
            responses=errors,
        )
    return app


app = create_app()
