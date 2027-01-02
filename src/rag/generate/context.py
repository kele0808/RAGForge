"""Use the same serialized evidence budget for offline measurement and generation."""

from dataclasses import dataclass, replace
from itertools import product

from openai.types.chat import ChatCompletionMessageParam

from rag.config import settings
from rag.domain import ChunkHit
from rag.domain.identifiers import targets
from rag.generate.citations import EvidenceIndex
from rag.generate.prompt import build_prompt


@dataclass(frozen=True)
class PackedContext:
    chunks: tuple[ChunkHit, ...]
    index: EvidenceIndex
    messages: list[ChatCompletionMessageParam]
    input_bytes: int
    repacked: bool = False


def pack_context(
    question: str,
    groups: list[list[ChunkHit]],
    *,
    strict: bool = True,
    reference: str = "",
    max_bytes: int | None = None,
) -> PackedContext | None:
    """At most eight groups for /chat. Never truncate an exception to save space."""

    def render(parents: tuple[tuple[ChunkHit, ...], ...]) -> PackedContext:
        index = EvidenceIndex.from_groups(parents)
        messages = build_prompt(question, index, strict=strict, reference=reference)
        size = sum(len(str(m["content"]).encode("utf-8")) for m in messages)
        return PackedContext(index.chunks, index, messages, size)

    limit = settings.context_max_bytes if max_bytes is None else max_bytes
    if type(limit) is not int or limit < 1:
        raise ValueError("Invalid context budget")
    packed = None
    retained: tuple[tuple[ChunkHit, ...], ...] = ()
    for group in groups:
        proposed = retained + (tuple(group),)
        candidate = render(proposed)
        if candidate.index and candidate.input_bytes <= limit:
            retained = proposed
            packed = candidate

    required = targets(question, reference) if strict else ()
    if (
        not packed
        or len(groups) > 8
        or not settings.context_repack_targets
        or packed.index.covers(required)
    ):
        return packed

    # A group rendered alone gives a lower bound on its incremental byte cost.
    # Joining arrays adds separators and later chunk numbers can grow in width.
    base = render(()).input_bytes
    needed = set(required)
    options = []
    for group in groups:
        single = render((tuple(group),))
        if single.index and single.input_bytes <= limit:
            options.append(
                (
                    single.chunks,
                    needed.intersection(single.index.visible_identifiers()),
                    single.input_bytes - base,
                )
            )

    if not needed.issubset(code for _, codes, _ in options for code in codes):
        return packed

    # Prefer inclusion at each rank. Only materialize viable combinations and
    # always measure the final JSON with its actual citation numbering.
    for flags in product((True, False), repeat=len(options)):
        chosen = [opt for opt, keep in zip(options, flags, strict=True) if keep]
        # Each join between nonempty passage arrays contributes ", ".
        if (
            not chosen
            or base + 2 * (len(chosen) - 1) + sum(cost for _, _, cost in chosen) > limit
        ):
            continue
        if not needed.issubset(code for _, codes, _ in chosen for code in codes):
            continue
        candidate = render(tuple(group for group, _, _ in chosen))
        if candidate.input_bytes <= limit and candidate.index.covers(required):
            return replace(candidate, repacked=True)
    return packed
