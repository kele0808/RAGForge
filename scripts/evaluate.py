"""Evaluate a local corpus through the retrieval service and append one CSV row."""

import argparse
import asyncio
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from rag.config import settings
from rag.eval.dataset import EvaluationInputError, load_dataset
from rag.eval.report import append_report, check_report
from rag.eval.runner import evaluate

ROOT = Path(__file__).resolve().parents[1]


def revision() -> str:
    """A dirty checkout must never be attributed to a clean release."""

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()

    sha = git("rev-parse", "HEAD")
    return sha + (
        "-dirty"
        if git("status", "--porcelain", "--", "src", "scripts", "uv.lock")
        else ""
    )


async def run(args: argparse.Namespace) -> None:
    data = load_dataset(args.golden, args.corpus)
    check_report(args.out)
    sha = revision()
    engine = create_async_engine(settings.database_url, hide_parameters=True)
    try:
        async with AsyncSession(engine) as session:
            row = await evaluate(
                session,
                data,
                user_id=args.user_id,
                top_k=args.top_k,
                recall_k=args.recall_k,
                rerank=args.rerank,
                openai=args.openai,
            )
    finally:
        await engine.dispose()
    row.update(timestamp=datetime.now(UTC).isoformat(timespec="seconds"), git_sha=sha)
    append_report(args.out, row)
    print(f"Recorded {row['n_questions']} questions in {args.out}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--golden", type=Path, default=ROOT / "fixtures/eval.jsonl")
    parser.add_argument(
        "--corpus", type=Path, default=ROOT / "fixtures/eval-corpus.jsonl"
    )
    parser.add_argument("--user-id", default="evaluator")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--recall-k", type=int, default=50)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--rerank", action="store_true", help="Use the cached cross-encoder"
    )
    parser.add_argument(
        "--openai",
        action="store_true",
        help="Send the corpus and queries to OpenAI for paid production embeddings",
    )
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        asyncio.run(run(args))
    except EvaluationInputError as error:
        parser.error(str(error))
    except Exception as error:  # noqa: BLE001 - redact all backend diagnostics
        # Connection and driver diagnostics can include SQL values and credentials.
        parser.exit(1, f"Evaluation failed ({type(error).__name__})\n")


if __name__ == "__main__":
    main()
