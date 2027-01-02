from types import SimpleNamespace

import pytest

from rag.config import settings
from rag.providers.embeddings import Embedder

pytestmark = pytest.mark.usefixtures("mock_model_permissions")

MODEL = "text-embedding-3-small"
DIM = 1536


class FakeEmbeddings:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    async def create(self, model, input):
        self.calls.append((model, list(input)))

        class Item:
            def __init__(self, index: int) -> None:
                self.index = index
                self.embedding = [float(index)] * DIM

        class Resp:
            def __init__(self, n: int) -> None:
                self.data = [Item(i) for i in range(n)]

        return Resp(len(input))


def _embedder(fake: FakeEmbeddings | None = None) -> tuple[Embedder, FakeEmbeddings]:
    fake = fake or FakeEmbeddings()
    client = SimpleNamespace(embeddings=fake)
    return Embedder(
        client=client, model=MODEL, dim=DIM, purpose="document_embedding"
    ), fake


@pytest.mark.asyncio
async def test_embed_texts_uses_configured_model_and_dim():
    embedder, fake = _embedder()
    vecs = await embedder.embed_text(["hello", "world"])
    assert len(fake.calls) == 1
    assert fake.calls[0][0] == settings.embedding_model
    assert len(vecs) == 2
    assert all(len(v) == DIM for v in vecs)
    assert vecs[0][0] == 0.0
    assert vecs[1][0] == 1.0


@pytest.mark.asyncio
async def test_embed_texts_uses_batches_over_64():
    embedder, fake = _embedder()
    texts = [f"hello {i}" for i in range(65)]
    vecs = await embedder.embed_text(texts)
    assert len(fake.calls) == 2
    assert len(fake.calls[0][1]) == 64
    assert len(fake.calls[1][1]) == 1
    assert len(vecs) == 65


@pytest.mark.asyncio
async def test_embed_texts_empty_skip_string():
    embedder, _ = _embedder()
    with pytest.raises(ValueError, match="empty"):
        await embedder.embed_text(["ok", "   "])


@pytest.mark.asyncio
async def test_embed_texts_rejects_wrong_dim():
    class BadEmbedding:
        async def create(self, model, input):
            return SimpleNamespace(
                data=[SimpleNamespace(index=0, embedding=[0.0, 1.0])]
            )

    embedder = Embedder(
        client=SimpleNamespace(embeddings=BadEmbedding()),
        model=MODEL,
        dim=DIM,
        purpose="document_embedding",
    )
    with pytest.raises(ValueError, match="dim"):
        await embedder.embed_text(["hello"])


@pytest.mark.parametrize("indices", [[], [0], [1, 1], [True, 0], [0, 2], [0, 1, 2]])
async def test_batch_requires_exactly_one_vector_per_index(indices):
    from unittest.mock import AsyncMock

    client = AsyncMock()
    client.embeddings.create.return_value.data = [
        SimpleNamespace(index=index, embedding=[1.0] * DIM) for index in indices
    ]
    with pytest.raises(ValueError):
        await Embedder(client, MODEL, DIM, purpose="document_embedding").embed_text(
            ["a", "b"]
        )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "1", 1e300, True])
async def test_vector_must_fit_pgvector(value):
    from unittest.mock import AsyncMock

    client = AsyncMock()
    client.embeddings.create.return_value.data = [
        SimpleNamespace(index=0, embedding=[value] * DIM)
    ]
    with pytest.raises(ValueError):
        await Embedder(client, MODEL, DIM, purpose="document_embedding").embed_text(
            ["a"]
        )


async def test_falsey_authorization_callback_cannot_be_skipped():
    class Guard:
        def __bool__(self):
            return False

        async def __call__(self):
            raise PermissionError("Access revoked")

    client = SimpleNamespace(embeddings=FakeEmbeddings())
    embedder = Embedder(
        client, MODEL, DIM, purpose="document_embedding", before_batch=Guard()
    )
    with pytest.raises(PermissionError, match="Access revoked"):
        await embedder.embed_text(["secret"])
    assert not client.embeddings.calls
