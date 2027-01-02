"""Compare Chinese lexical strategies locally without calling a model."""

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from rag.config import settings
from rag.eval.chinese import compare_chinese
from rag.eval.dataset import EvaluationInputError, load_dataset
from rag.eval.xquad import SOURCE_SHA256, load_retrieval_holdout

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--xquad-holdout", type=Path, help="Pinned public xquad.zh.json"
    )
    parser.add_argument(
        "--definition-terms",
        action="store_true",
        help="Compare Han bigrams with and without definition term matching",
    )
    args = parser.parse_args()
    if args.xquad_holdout:
        try:
            data = load_retrieval_holdout(args.xquad_holdout)
        except EvaluationInputError as exc:
            parser.error(str(exc))
    else:
        data = load_dataset(FIXTURES / "eval.jsonl", FIXTURES / "eval-corpus.jsonl")
    engine = create_async_engine(settings.database_url, hide_parameters=True)
    try:
        async with AsyncSession(engine) as session:
            result = await compare_chinese(
                session, data, definition_terms=args.definition_terms
            )
            if args.xquad_holdout:
                result.update(
                    source_sha256=SOURCE_SHA256, partition="xquad-zh-unused-unique-v1"
                )
            print(json.dumps(result))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as error:  # noqa: BLE001 - Never expose query parameters or credentials.
        raise SystemExit(f"Evaluation failed ({type(error).__name__})") from None
