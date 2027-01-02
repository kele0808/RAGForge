"""One authorized retrieval per resolved question, with no persistent memory."""

import asyncio
import re
from contextvars import Context
from functools import cache
from typing import Literal

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context
from openai import AsyncOpenAI

from rag.config import settings
from rag.domain import Answer, AnswerStatus, RetrieveRequest
from rag.domain.identifiers import targets
from rag.generate.answer import AnswerGenerator
from rag.generate.citations import no_evidence
from rag.generate.context import pack_context
from rag.generate.rewrite import Conversation, Turn, select_reference
from rag.qa.diagnostics import ChatTrace
from rag.qa.state import GraphInput, GraphOutput, RAGState, RequestContext
from rag.retrieve.context import ContextReader
from rag.retrieve.lexical import LexicalSearcher
from rag.retrieve.service import RetrieveService
from rag.retrieve.vector import VectorSearcher


async def _rewrite(
    state: RAGState, runtime: Runtime[RequestContext]
) -> dict[str, object]:
    reference = await select_reference(
        state["conversation"],
        client=runtime.context.rewrite_client,
        request_id=runtime.context.request_id,
    )
    if reference is None:
        return {
            "answer": Answer(
                "请明确你指的是哪个对象或哪项规定。",
                [],
                AnswerStatus.NEEDS_CLARIFICATION,
            )
        }
    return {"reference": reference}


def _route(state: RAGState) -> Literal["clarify", "retrieve"]:
    return "clarify" if "answer" in state else "retrieve"


async def _retrieve(
    state: RAGState, runtime: Runtime[RequestContext]
) -> dict[str, object]:
    ctx = runtime.context
    request = RetrieveRequest(
        user_id=ctx.user_id,
        query=state["conversation"].question,
        top_k=8,
        reference=state["reference"],
    )
    return {"hits": await ctx.retriever.retrieve(request)}


async def _generate(state: RAGState, runtime: Runtime[RequestContext]) -> GraphOutput:
    ctx = runtime.context
    question = state["conversation"].question
    reference = state["reference"]
    if ctx.context_reader is not None:
        required = targets(question, reference) if ctx.generator.strict else ()
        groups = await ctx.context_reader.expand(
            state["hits"],
            user_id=ctx.user_id,
            verify_identifiers=bool(required),
        )
        packed = pack_context(
            question, groups, strict=ctx.generator.strict, reference=reference
        )
        if ctx.trace is not None:
            ctx.trace.record_context(groups, packed, required)
        answer = await ctx.generator.generate_packed(
            question, packed, reference=reference
        )
        # Uncited context can influence selection. Skipped groups cannot.
        if packed is not None and answer.status in (
            AnswerStatus.EXTRACTED,
            AnswerStatus.UNVERIFIED,
        ):
            if ctx.trace is not None:
                ctx.trace.snapshot = "pending"
            matches = await ctx.context_reader.matches_snapshot(
                packed.chunks, user_id=ctx.user_id
            )
            if ctx.trace is not None:
                ctx.trace.snapshot = "match" if matches else "mismatch"
            if not matches:
                answer = no_evidence()
    else:
        # Standalone callers may inject non-SQL retrievers without a parent store.
        answer = await ctx.generator.generate(
            question, state["hits"], reference=reference
        )
    return {"answer": answer}


@cache
def _compiled_graph() -> CompiledStateGraph[
    RAGState, RequestContext, GraphInput, GraphOutput
]:
    # Only topology is shared. No captured sessions, checkpointer or model clients.
    graph = StateGraph(
        RAGState,
        context_schema=RequestContext,
        input_schema=GraphInput,
        output_schema=GraphOutput,
    )
    graph.add_node("rewrite", _rewrite)
    graph.add_node("retrieve", _retrieve)
    graph.add_node("generate", _generate)
    graph.add_edge(START, "rewrite")
    graph.add_conditional_edges(
        "rewrite", _route, {"clarify": END, "retrieve": "retrieve"}
    )
    graph.add_edge("retrieve", "generate")
    graph.add_edge("generate", END)
    return graph.compile(checkpointer=False)


async def run_rag(
    *,
    user_id: str,
    question: str,
    retriever: RetrieveService,
    generator: AnswerGenerator,
    history: list[Turn] | None = None,
    rewrite_client: AsyncOpenAI | None = None,
    context_reader: ContextReader | None = None,
    request_id: str | None = None,
    trace: ChatTrace | None = None,
) -> Answer:
    """Call with authenticated identity and history authorized for this request."""
    if (
        not isinstance(user_id, str)
        or not user_id.strip()
        or re.search(r"[\x00\ud800-\udfff]", user_id)
    ):
        raise ValueError("user_id is required")
    # Built-in SQL callers must not silently lose parent expansion or the
    # final ACL check when they omit the HTTP dependency factory.
    if context_reader is None and isinstance(retriever, RetrieveService):
        sources = (retriever.lexical, retriever.vector)
        sql = [s for s in sources if isinstance(s, (LexicalSearcher, VectorSearcher))]
        if sql:
            # UUIDs are local to a store. Never resolve mixed-source hits
            # against whichever database happened to be listed first.
            if len(sql) != len(sources) or sql[0].session is not sql[1].session:
                raise ValueError(
                    "Ambiguous SQL sources require an explicit context_reader"
                )
            context_reader = ContextReader(sql[0].session)
    context = RequestContext(
        user_id, retriever, generator, rewrite_client, context_reader, request_id, trace
    )
    # Validate and copy caller-owned messages before LangGraph schedules any nodes.
    conversation = Conversation(
        question=question, history=[] if history is None else history
    )
    inputs = GraphInput(conversation=conversation)
    # A parent LangChain tracer can override tracing_context(enabled=False).
    # Start with empty contextvars. Request dependencies are passed explicitly.
    async with asyncio.timeout(settings.rag_timeout_seconds):
        return await asyncio.create_task(_invoke(inputs, context), context=Context())


async def _invoke(inputs: GraphInput, context: RequestContext) -> Answer:
    # Also disable tracing enabled through environment variables.
    with tracing_context(enabled=False):
        result = await _compiled_graph().ainvoke(inputs, context=context)
    return result["answer"]
