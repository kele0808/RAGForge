"""Measure answer-span coverage without calling an external provider."""

import argparse
import asyncio
import json
from hashlib import sha256
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from rag.config import settings
from rag.eval.context_coverage import Span, benchmark
from rag.eval.dataset import EvaluationInputError, load_dataset
from rag.eval.xquad import SOURCE_SHA256, load_holdout

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _development_set():
    data = load_dataset(FIXTURES / "eval.jsonl", FIXTURES / "eval-corpus.jsonl")
    raw = (FIXTURES / "eval-spans.jsonl").read_bytes()
    labels = raw.decode("utf-8").splitlines()
    docs, cases = [], []
    if len(data.passages) != 5 * len(data.questions):
        raise ValueError("Unexpected XQuAD group size")
    for i, (q, line) in enumerate(zip(data.questions, labels, strict=True)):
        label = json.loads(line)
        group = data.passages[i * 5 : i * 5 + 5]
        # Rotate the original positive through all five positions.
        positive = group.pop(0)
        group.insert(i % 5, positive)
        if (
            label["id"] != q.notes
            or q.expected_chunk_ids != [positive.chunk_id]
            or not 0 <= label["start"] < label["end"] <= len(positive.content)
        ):
            raise ValueError("Invalid XQuAD annotation")
        docs.append("\n\n".join(p.content for p in group))
        shift = sum(len(p.content) + 2 for p in group[: i % 5])
        cases.append(
            (q.question, Span(str(i), shift + label["start"], shift + label["end"]))
        )
    return (
        docs,
        cases,
        {"dataset_sha256": data.digest, "spans_sha256": sha256(raw).hexdigest()},
    )


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--budgets",
        nargs="+",
        type=int,
        default=(),
        help="Additional parent budgets in bytes",
    )
    parser.add_argument(
        "--xquad-holdout", type=Path, help="Pinned public xquad.zh.json"
    )
    args = parser.parse_args()
    if args.xquad_holdout:
        try:
            docs, cases = load_holdout(args.xquad_holdout)
        except EvaluationInputError as exc:
            parser.error(str(exc))
        provenance = {
            "source_sha256": SOURCE_SHA256,
            "partition": "xquad-zh-unused-unique-v1",
        }
    else:
        docs, cases, provenance = _development_set()
    engine = create_async_engine(settings.database_url, hide_parameters=True)
    try:
        async with AsyncSession(engine) as session:
            result = await benchmark(session, docs, cases, budgets=tuple(args.budgets))
            result.update(provenance)
            print(json.dumps(result))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
