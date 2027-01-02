"""Reconstruct the unused half of the pinned public Chinese XQuAD snapshot."""

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from rag.eval.context_coverage import Span
from rag.eval.dataset import Dataset, EvaluationInputError, Passage, Question

SOURCE_SHA256 = "691d0b3359bc6b8faa8de931dfdfe21d50a65861ae348e32a0d1a0190b0c8835"


def _validated_partition(
    paragraphs: list[dict],
) -> tuple[list[str], list[tuple[str, Span]], list[Passage], list[Question]]:
    """Check disjointness before removing ambiguous labels or joining paragraphs."""
    if not paragraphs or len(paragraphs) % 10:
        raise EvaluationInputError("Incomplete XQuAD partition")
    previous = [p for i, p in enumerate(paragraphs) if i % 10 < 5]
    unused = [p for i, p in enumerate(paragraphs) if i % 10 >= 5]
    known = {p["context"].strip() for p in previous}
    questions = {q["question"].strip() for p in previous for q in p["qas"]}
    seen = {q["id"] for p in previous for q in p["qas"]}
    frequencies = Counter(q["question"].strip() for p in unused for q in p["qas"])
    if questions.intersection(frequencies):
        raise EvaluationInputError("Repeated XQuAD question")

    docs, cases = [], []
    passages, labels = [], []
    for first in range(0, len(unused), 5):
        parts = []
        shift = 0
        for paragraph in unused[first : first + 5]:
            raw = paragraph["context"]
            text = raw.strip()
            if not text or text in known:
                raise EvaluationInputError("Repeated or empty XQuAD paragraph")
            known.add(text)
            # Derive IDs from original paragraph positions, before joining.
            pos = 2 * first + 5 + len(parts)
            key = f"xquad-zh-{pos:03d}"
            passages.append(Passage(chunk_id=key, content=text))
            for qa in paragraph["qas"]:
                if qa["id"] in seen:
                    raise EvaluationInputError("Repeated XQuAD ID")
                seen.add(qa["id"])
                question = qa["question"].strip()
                if frequencies[question] > 1:
                    continue
                # Source annotations count Unicode characters before trimming.
                answer = qa["answers"][0]
                start = answer["answer_start"] - (len(raw) - len(raw.lstrip()))
                end = start + len(answer["text"])
                if (
                    not 0 <= start < end <= len(text)
                    or text[start:end] != answer["text"]
                ):
                    raise EvaluationInputError("Misaligned XQuAD annotation")
                span = Span(str(len(docs)), shift + start, shift + end)
                cases.append((question, span))
                labels.append(
                    Question(
                        question=question, expected_chunk_ids=[key], notes=qa["id"]
                    )
                )
            parts.append(text)
            shift += len(text) + 2
        docs.append("\n\n".join(parts))
    return docs, cases, passages, labels


def partition(paragraphs: list[dict]) -> tuple[list[str], list[tuple[str, Span]]]:
    docs, cases, _, _ = _validated_partition(paragraphs)
    return docs, cases


def retrieval_partition(paragraphs: list[dict]) -> Dataset:
    """Fingerprint the actual ordered question and passage rows, not just the source."""
    _, _, passages, questions = _validated_partition(paragraphs)
    digest = sha256()
    for rows in (questions, passages):
        block = sha256()
        for row in rows:
            block.update(row.model_dump_json().encode() + b"\n")
        digest.update(block.digest())
    return Dataset(questions, passages, digest.hexdigest())


def _source(path: Path) -> list[dict]:
    """Accept only the reviewed public data source, before parsing any rows."""
    try:
        raw = path.read_bytes()
    except OSError:
        raise EvaluationInputError("Cannot read public XQuAD file") from None
    if sha256(raw).hexdigest() != SOURCE_SHA256:
        raise EvaluationInputError("Unexpected XQuAD source digest")
    return [p for topic in json.loads(raw)["data"] for p in topic["paragraphs"]]


def load_holdout(path: Path) -> tuple[list[str], list[tuple[str, Span]]]:
    return partition(_source(path))


def load_retrieval_holdout(path: Path) -> Dataset:
    return retrieval_partition(_source(path))
