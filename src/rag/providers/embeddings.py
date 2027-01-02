"""Batch embeddings with strict provider response validation."""

from collections.abc import Awaitable, Callable
from typing import get_args
from uuid import UUID

from openai import AsyncOpenAI

from rag.config import EmbeddingPurpose
from rag.providers.usage import invoke_model

_BATCH_SIZE = 64
_FLOAT32_MAX = 3.4028234663852886e38


class InvalidEmbeddingError(ValueError):
    """A provider batch cannot be safely matched to its input passages."""


class Embedder:
    def __init__(
        self,
        client: AsyncOpenAI,
        model: str,
        dim: int,
        *,
        request_id: str | None = None,
        purpose: EmbeddingPurpose,
        before_batch: Callable[[], Awaitable[UUID | None]] | None = None,
    ) -> None:
        # A chat grant must never authorize embedding, even for direct callers.
        if purpose not in get_args(EmbeddingPurpose):
            raise ValueError("Invalid embedding purpose")
        self._before_batch = before_batch
        self._purpose = purpose
        self.request_id = request_id
        self.client = client
        self.model = model
        self.dim = dim

    async def embed_text(self, texts: list[str]) -> list[list[float]]:
        """Validate each batch before returning any vectors to the caller."""
        if any(not text.strip() for text in texts):
            raise ValueError("empty text cannot be embedded")
        vectors = []
        for start in range(0, len(texts), _BATCH_SIZE):
            batch = texts[start : start + _BATCH_SIZE]
            # Keep the receipt local to this batch, even on concurrent calls.
            reference = (
                await self._before_batch() if self._before_batch is not None else None
            )
            response = await invoke_model(
                self._purpose,
                self.client.embeddings.create,
                request_id=reference.hex if reference is not None else self.request_id,
                model=self.model,
                input=batch,
            )
            items = getattr(response, "data", None)
            if not isinstance(items, list) or len(items) != len(batch):
                raise InvalidEmbeddingError("Unexpected embedding count")
            indexed: dict[int, list[float]] = {}
            for item in items:
                index = getattr(item, "index", None)
                if (
                    type(index) is not int
                    or not 0 <= index < len(batch)
                    or index in indexed
                ):
                    raise InvalidEmbeddingError("Invalid embedding index")
                vector = getattr(item, "embedding", None)
                if not isinstance(vector, list) or len(vector) != self.dim:
                    raise InvalidEmbeddingError("Embedding dimension mismatch")
                # pgvector stores finite, single-precision components.
                if any(
                    type(x) not in (int, float)
                    or not -_FLOAT32_MAX <= x <= _FLOAT32_MAX
                    for x in vector
                ):
                    raise InvalidEmbeddingError("Invalid embedding component")
                indexed[index] = vector
            vectors.extend(indexed[i] for i in range(len(batch)))
        return vectors
