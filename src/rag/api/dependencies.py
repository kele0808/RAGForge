"""Request-scoped service factories and authenticated database sessions."""

from collections.abc import AsyncIterator
from functools import partial
from typing import Annotated, Protocol

from fastapi import Depends, HTTPException, Request
from openai import AsyncOpenAI
from sqlalchemy.ext.asyncio import AsyncSession

from rag.config import settings
from rag.domain import Answer
from rag.generate.answer import AnswerGenerator
from rag.generate.rewrite import Turn
from rag.ingest.pipeline import IngestPipeline
from rag.providers.embeddings import Embedder
from rag.qa import run_rag
from rag.qa.diagnostics import ChatTrace
from rag.retrieve.context import ContextReader
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.service import RetrievalTrace, RetrieveService
from rag.retrieve.vector import VectorSearcher
from rag.store.directory import require_active, resolve_subject
from rag.store.repository import Repository
from rag.store.row_security import bind_transactions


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
        request_id=request.state.request_id,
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
        request_id=request.state.request_id,
        before_batch=partial(require_active, session, request.state.user_id),
    )
    request.state.retrieval = RetrievalTrace()
    vector = VectorSearcher(session, embedder)
    request.state.scan_paths = vector.scan_paths
    return RetrieveService(
        LexicalSearcher(session),
        vector,
        request.app.state.reranker,
        request_trace=request.state.retrieval,
    )


class GraphRunner(Protocol):
    async def __call__(
        self, *, user_id: str, question: str, history: list[Turn]
    ) -> Answer: ...


async def get_graph_runner(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    service: Annotated[RetrieveService, Depends(get_retrieve_service)],
    client: Annotated[AsyncOpenAI, Depends(get_client)],
) -> GraphRunner:
    request.state.chat_trace = ChatTrace()
    return partial(
        run_rag,
        trace=request.state.chat_trace,
        retriever=service,
        request_id=request.state.request_id,
        generator=AnswerGenerator(
            client, settings.chat_model, request_id=request.state.request_id
        ),
        rewrite_client=client,
        context_reader=ContextReader(session),
    )
