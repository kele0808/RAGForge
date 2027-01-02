"""Separate trusted request dependencies from mutable graph channels."""

from dataclasses import dataclass
from typing import NotRequired, TypedDict

from openai import AsyncOpenAI

from rag.domain import Answer, ChunkHit
from rag.generate.answer import AnswerGenerator
from rag.generate.rewrite import Conversation, Turn
from rag.qa.diagnostics import ChatTrace
from rag.retrieve.context import ContextReader
from rag.retrieve.service import RetrieveService

__all__ = ["GraphInput", "GraphOutput", "RAGState", "RequestContext", "Turn"]


@dataclass(frozen=True)
class RequestContext:
    user_id: str
    retriever: RetrieveService
    generator: AnswerGenerator
    rewrite_client: AsyncOpenAI | None
    context_reader: ContextReader | None
    request_id: str | None = None
    trace: ChatTrace | None = None


class GraphInput(TypedDict):
    conversation: Conversation


class RAGState(GraphInput):
    reference: NotRequired[str]
    hits: NotRequired[list[ChunkHit]]
    answer: NotRequired[Answer]


class GraphOutput(TypedDict):
    answer: Answer
