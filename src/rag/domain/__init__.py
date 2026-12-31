"""Framework-independent contracts for retrieval and generation."""

from rag.domain.answers import Answer, AnswerStatus, Citation
from rag.domain.retrieval import ChunkHit, RetrieveRequest

__all__ = ["Answer", "AnswerStatus", "ChunkHit", "Citation", "RetrieveRequest"]
