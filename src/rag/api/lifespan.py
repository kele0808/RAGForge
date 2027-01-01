"""Manage process-wide resources independently of per-request dependencies."""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from openai import AsyncOpenAI
from sqlalchemy.ext.asyncio import async_sessionmaker

from rag.config import settings
from rag.retrieve.rerank import CrossEncoderReranker
from rag.store.database import create_runtime_engine
from rag.store.row_security import (
    check_ingestion_role,
    check_runtime_role,
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncExitStack() as stack:
        engine = create_runtime_engine(settings.database_url)
        stack.push_async_callback(engine.dispose)
        if settings.ingestion_bucket:
            await check_ingestion_role(engine, worker=False)
            if settings.ingestion_mode == "mixed":
                logging.getLogger(__name__).warning(
                    "Mixed ingestion enabled: synchronous uploads bypass individual approval"
                )
        elif settings.department_sharing_enabled:
            await check_runtime_role(engine)
        if settings.policy_lookup_enabled and not settings.reviewed_only:
            raise RuntimeError("Policy lookup requires reviewed ingestion")
        app.state.sessions = async_sessionmaker(engine, expire_on_commit=False)
        app.state.reranker = CrossEncoderReranker(settings.rerank_model)
        app.state.client = None
        if settings.openai_api_key:
            app.state.client = await stack.enter_async_context(
                AsyncOpenAI(api_key=settings.openai_api_key, max_retries=0)
            )
        yield
