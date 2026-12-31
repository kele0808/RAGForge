"""Register all ORM classes when Alembic imports the model package."""

from rag.store.models.base import Base
from rag.store.models.chunk import EMBEDDING_DIM, Chunk
from rag.store.models.document import Document
from rag.store.models.legacy_binding import LegacyBinding
from rag.store.models.principal import Principal

__all__ = ["Base", "Chunk", "Document", "EMBEDDING_DIM", "LegacyBinding", "Principal"]
