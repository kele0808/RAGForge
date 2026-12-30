"""Measure retrieval sensitivity to a forced historical reference locally."""

import asyncio
import json
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from rag.config import settings
from rag.eval.dataset import load_dataset
from rag.eval.query_views import compare_views

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


async def main() -> None:
    data = load_dataset(FIXTURES / "eval.jsonl", FIXTURES / "eval-corpus.jsonl")
    engine = create_async_engine(settings.database_url, hide_parameters=True)
    try:
        async with AsyncSession(engine) as session:
            print(json.dumps(await compare_views(session, data)))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
