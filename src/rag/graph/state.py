"""Separate trusted request dependencies from mutable graph channels."""

from dataclasses import dataclass
from typing import NotRequired, TypedDict

from openai import AsyncOpenAI

from rag.generate.answer import AnswerGenerator
from rag.generate.rewrite import Conversation, Turn
from rag.retrieve.context import ContextReader
from rag.retrieve.service import RetrieveService
from rag.types import Answer, ChunkHit

__all__ = ["GraphInput", "GraphOutput", "RAGState", "RequestContext", "Turn"]


@dataclass(frozen=True)
class RequestContext:
    user_id: str
    retriever: RetrieveService
    generator: AnswerGenerator
    rewrite_client: AsyncOpenAI | None
    context_reader: ContextReader | None


class GraphInput(TypedDict):
    conversation: Conversation


class RAGState(GraphInput):
    reference: NotRequired[str]
    rewritten: NotRequired[str]
    hits: NotRequired[list[ChunkHit]]
    answer: NotRequired[Answer]


class GraphOutput(TypedDict):
    answer: Answer
