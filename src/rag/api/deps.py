"""Application-owned resources and request-scoped dependency factories."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from typing import Annotated, Protocol

from fastapi import Depends, FastAPI, HTTPException, Request
from openai import AsyncOpenAI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from rag.config import settings
from rag.generate.answer import AnswerGenerator
from rag.generate.rewrite import Turn
from rag.graph import run_rag
from rag.ingest.embedder import Embedder
from rag.ingest.pipeline import IngestPipeline
from rag.retrieve.context import ContextReader
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.rerank import CrossEncoderReranker
from rag.retrieve.service import RetrieveService
from rag.retrieve.vector import VectorSearcher
from rag.store.directory import require_active, resolve_subject
from rag.store.repository import Repository
from rag.store.row_security import bind_transactions, check_runtime_role
from rag.types import Answer


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncExitStack() as stack:
        engine = create_async_engine(
            settings.database_url,
            pool_pre_ping=True,
            hide_parameters=True,
            isolation_level="READ COMMITTED",  # Recheck after model work in this session.
        )
        stack.push_async_callback(engine.dispose)
        if settings.department_sharing_enabled:
            await check_runtime_role(engine)
        app.state.sessions = async_sessionmaker(engine, expire_on_commit=False)
        app.state.reranker = CrossEncoderReranker(settings.rerank_model)
        app.state.client = None
        if settings.openai_api_key:
            app.state.client = await stack.enter_async_context(
                AsyncOpenAI(api_key=settings.openai_api_key, max_retries=0)
            )
        yield


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessions() as session:
        yield session


async def authenticate_principal(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> None:
    # End this read before upload/delete start their own transactions.
    async with session.begin():
        request.state.user_id = await resolve_subject(session, request.state.user_id)
    bind_transactions(session, request.state.user_id)


async def get_client(request: Request) -> AsyncOpenAI:
    if request.app.state.client is None:
        raise HTTPException(503)
    return request.app.state.client


async def get_document_embedder(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    client: Annotated[AsyncOpenAI, Depends(get_client)],
) -> Embedder:
    return Embedder(
        client,
        settings.embedding_model,
        settings.embedding_dim,
        purpose="document_embedding",
        before_batch=partial(require_active, session, request.state.user_id),
    )


async def get_pipeline(
    session: Annotated[AsyncSession, Depends(get_session)],
    embedder: Annotated[Embedder, Depends(get_document_embedder)],
) -> IngestPipeline:
    return IngestPipeline(Repository(session), embedder)


async def get_retrieve_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    client: Annotated[AsyncOpenAI, Depends(get_client)],
) -> RetrieveService:
    embedder = Embedder(
        client,
        settings.embedding_model,
        settings.embedding_dim,
        purpose="query_embedding",
        before_batch=partial(require_active, session, request.state.user_id),
    )
    return RetrieveService(
        LexicalSearcher(session),
        VectorSearcher(session, embedder),
        request.app.state.reranker,
    )


class GraphRunner(Protocol):
    async def __call__(
        self, *, user_id: str, question: str, history: list[Turn]
    ) -> Answer: ...


async def get_graph_runner(
    session: Annotated[AsyncSession, Depends(get_session)],
    service: Annotated[RetrieveService, Depends(get_retrieve_service)],
    client: Annotated[AsyncOpenAI, Depends(get_client)],
) -> GraphRunner:
    return partial(
        run_rag,
        retriever=service,
        generator=AnswerGenerator(client, settings.chat_model),
        rewrite_client=client,
        context_reader=ContextReader(session),
    )
