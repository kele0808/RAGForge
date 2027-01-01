"""ASGI entry point. Run behind a trusted gateway with --no-proxy-headers."""

from fastapi import Depends, FastAPI
from fastapi.security import APIKeyHeader

from rag.api.boundary import GatewayBoundary
from rag.api.dependencies import authenticate_principal
from rag.api.errors import Problem, register_errors
from rag.api.lifespan import lifespan
from rag.api.routes.chat import router as chat_router
from rag.api.routes.documents import router as ingest_router
from rag.api.routes.health import health, ready
from rag.api.routes.ingestion_jobs import router as jobs_router
from rag.api.routes.policies import router as policies_router
from rag.api.routes.retrieval import router as retrieve_router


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
    for router in (
        ingest_router,
        jobs_router,
        policies_router,
        retrieve_router,
        chat_router,
    ):
        app.include_router(
            router,
            dependencies=[Depends(identity), Depends(authenticate_principal)],
            responses=errors,
        )
    return app


app = create_app()
