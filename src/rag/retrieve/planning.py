"""Bound query fan-out while preserving verbatim user turns and exact targets."""

from dataclasses import dataclass

from rag.domain import ChunkHit, RetrieveRequest
from rag.domain.identifiers import exact_identifier, identifiers, targets


@dataclass(frozen=True)
class Route:
    text: str
    limit: int


@dataclass(frozen=True)
class QueryPlan:
    resolved: str
    targets: tuple[str, ...]
    lexical: tuple[Route, ...]
    vector: tuple[Route, ...]


def _allocate(queries: list[str], budget: int) -> tuple[Route, ...]:
    """Split one modality's row budget. Earlier routes receive any remainder."""
    unique = list(dict.fromkeys(queries))[:budget]
    count, extra = divmod(budget, len(unique))
    return tuple(Route(q, count + int(i < extra)) for i, q in enumerate(unique))


def plan_query(req: RetrieveRequest, budget: int) -> QueryPlan:
    if not req.query.strip() or budget < 1:
        raise ValueError("Expected a nonempty question and positive candidate budget")
    resolved = req.query
    if req.reference.strip() and req.reference != req.query:
        resolved = req.reference + "\n" + req.query
    required = targets(req.query, req.reference)
    views = [req.query, resolved]
    # Only two additional probes. Keep the entire target set for validation.
    lexical = [*required[:2], *(exact_identifier(q) or q for q in views)]
    return QueryPlan(
        resolved, required, _allocate(lexical, budget), _allocate(views, budget)
    )


def _cover(matches: list[set[str]], limit: int) -> tuple[int, ...]:
    """For at most eight targets keep one shortest, best-ranked path per subset."""
    paths: dict[frozenset[str], tuple[int, ...]] = {frozenset(): ()}
    for index, codes in enumerate(matches):
        if not codes:
            continue
        for known, path in list(paths.items()):
            if len(path) >= limit or codes <= known:
                continue
            new = known | codes
            candidate = (*path, index)
            old = paths.get(new)
            if old is None or (len(candidate), candidate) < (len(old), old):
                paths[new] = candidate
    return min(paths.items(), key=lambda pair: (-len(pair[0]), len(pair[1]), pair[1]))[
        1
    ]


def prioritize_targets(
    hits: list[ChunkHit], required: tuple[str, ...], limit: int
) -> list[ChunkHit]:
    """Maximize coverage before filling the remaining seats by existing rank."""
    if not required:
        return hits[:limit]
    missing = set(required)
    matches = [missing.intersection(identifiers(h.content)) for h in hits]
    if len(required) <= 8:
        chosen = list(_cover(matches, limit))
    else:
        # Never let a caller-controlled list cause exponential growth.
        chosen = []
        while missing and len(chosen) < limit:
            best = max(
                range(len(hits)), key=lambda i: len(matches[i] & missing), default=None
            )
            if best is None or not matches[best] & missing:
                break
            chosen.append(best)
            missing -= matches[best]
    reserved = set(chosen)
    return (
        [hits[i] for i in chosen] + [h for i, h in enumerate(hits) if i not in reserved]
    )[:limit]
