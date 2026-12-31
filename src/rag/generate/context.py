"""Use the same serialized evidence budget for offline measurement and generation."""

from dataclasses import dataclass

from openai.types.chat import ChatCompletionMessageParam

from rag.config import settings
from rag.domain import ChunkHit
from rag.generate.citations import EvidenceIndex
from rag.generate.prompt import build_prompt


@dataclass(frozen=True)
class PackedContext:
    chunks: tuple[ChunkHit, ...]
    index: EvidenceIndex
    messages: list[ChatCompletionMessageParam]
    input_bytes: int


def pack_context(
    question: str,
    groups: list[list[ChunkHit]],
    *,
    strict: bool = True,
    reference: str = "",
) -> PackedContext | None:
    """At most eight groups for /chat. Never truncate an exception to save space."""
    packed = None
    for group in groups:
        candidate = (packed.chunks if packed else ()) + tuple(group)
        index = EvidenceIndex(candidate)
        messages = build_prompt(question, index, strict=strict, reference=reference)
        size = sum(len(str(m["content"]).encode("utf-8")) for m in messages)
        if index and size <= settings.context_max_bytes:
            packed = PackedContext(candidate, index, messages, size)
    return packed
