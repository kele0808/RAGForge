"""Public liveness and bounded database readiness probes."""

import asyncio
from typing import Annotated

from fastapi import Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from rag.api.dependencies import get_session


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
