"""Compare Chinese lexical strategies locally without calling a model."""

import asyncio
import json
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from rag.config import settings
from rag.eval.chinese import compare_chinese
from rag.eval.dataset import load_dataset

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


async def main() -> None:
    data = load_dataset(FIXTURES / "eval.jsonl", FIXTURES / "eval-corpus.jsonl")
    engine = create_async_engine(settings.database_url, hide_parameters=True)
    try:
        async with AsyncSession(engine) as session:
            print(json.dumps(await compare_chinese(session, data)))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as error:  # noqa: BLE001 - Never expose query parameters or credentials.
        raise SystemExit(f"Evaluation failed ({type(error).__name__})") from None
