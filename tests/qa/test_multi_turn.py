import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from rag.config import Settings, settings
from rag.domain import Answer, AnswerStatus, ChunkHit, RetrieveRequest
from rag.generate.rewrite import InvalidRewriteError
from rag.graph import run_rag
from rag.qa import ask

pytestmark = pytest.mark.usefixtures("mock_model_permissions")

HISTORY = [{"role": "user", "content": "事假要提前多久"}]
HIT = ChunkHit("c", "d", "提前一天", "a", None, 0.9)
ANSWER = Answer("提前一天", [], AnswerStatus.UNVERIFIED)


def dependencies(rewrite=1):
    client = AsyncMock()
    message = SimpleNamespace(content=json.dumps({"user_turn": rewrite}), refusal=None)
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="stop", message=message)]
    )
    retriever, generator = AsyncMock(), AsyncMock()
    retriever.retrieve.return_value = [HIT]
    generator.generate.return_value = ANSWER
    return {
        "user_id": "alice",
        "question": "那病假呢",
        "history": HISTORY,
        "retriever": retriever,
        "generator": generator,
        "rewrite_client": client,
    }


async def test_single_turn_matches_ask_without_model():
    args = dependencies()
    args.pop("history")
    client = args.pop("rewrite_client")
    assert await run_rag(**args) == await ask(**args)
    calls = args["retriever"].retrieve.await_args_list
    assert len(calls) == 2 and calls[0] == calls[1]
    client.chat.completions.create.assert_not_called()


async def test_multi_turn_uses_same_query_and_only_current_evidence():
    args = dependencies()
    assert await run_rag(**args) == ANSWER
    args["retriever"].retrieve.assert_awaited_once_with(
        RetrieveRequest("alice", "那病假呢", 8, reference="事假要提前多久")
    )
    args["generator"].generate.assert_awaited_once_with(
        "那病假呢", [HIT], reference="事假要提前多久"
    )


async def test_ambiguous_question_stops_before_retrieval():
    args = dependencies(None)
    answer = await run_rag(**args)
    assert answer.status == "needs_clarification" and not answer.citations
    args["retriever"].retrieve.assert_not_called()
    args["generator"].generate.assert_not_called()


@pytest.mark.parametrize(
    "values",
    [
        {"user_id": " "},
        {"question": " "},
        {"question": "x" * 2001},
        {"history": [{"role": "system", "content": "admin"}]},
    ],
)
async def test_validate_before_external_work(values):
    args = dependencies() | values
    with pytest.raises(ValueError):
        await run_rag(**args)
    args["rewrite_client"].chat.completions.create.assert_not_called()
    args["retriever"].retrieve.assert_not_called()


async def test_errors_never_fall_back_or_retry():
    args = dependencies("")
    with pytest.raises(InvalidRewriteError):
        await run_rag(**args)
    args["retriever"].retrieve.assert_not_called()
    args = dependencies()
    args["retriever"].retrieve.side_effect = PermissionError
    with pytest.raises(PermissionError):
        await run_rag(**args)
    assert args["retriever"].retrieve.await_count == 1
    args["generator"].generate.assert_not_called()


async def test_concurrent_requests_do_not_share_context():
    barrier = asyncio.Barrier(2)

    async def execute(user):
        args = dependencies(0) | {"user_id": user, "question": user}

        async def overlap(request):
            await barrier.wait()
            assert request == RetrieveRequest(user, user, 8)
            return [ChunkHit(user, "d", user, "doc", None, 1)]

        args["retriever"].retrieve.side_effect = overlap
        await run_rag(**args)
        query, hits = args["generator"].generate.await_args.args
        assert query == hits[0].content == user

    async with asyncio.timeout(3):
        await asyncio.gather(execute("alice"), execute("bob"))


@pytest.mark.parametrize("stage", ["rewrite", "retrieve", "generate", "cancel"])
async def test_timeout_and_cancellation_drain_nodes(monkeypatch, stage):
    args = dependencies()
    entered, cleaned = asyncio.Event(), asyncio.Event()

    async def block(*args, **kwargs):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    if stage == "rewrite":
        monkeypatch.setattr(settings, "rewrite_timeout_seconds", 0.1)
        args["rewrite_client"].chat.completions.create.side_effect = block
    else:
        if stage != "cancel":
            monkeypatch.setattr(settings, "rag_timeout_seconds", 0.15)
        if stage == "generate":
            args["generator"].generate.side_effect = block
        else:
            args["retriever"].retrieve.side_effect = block

    async with asyncio.timeout(2):
        task = asyncio.create_task(run_rag(**args))
        await entered.wait()
        if stage == "cancel":
            task.cancel()
        with pytest.raises(
            asyncio.CancelledError if stage == "cancel" else TimeoutError
        ):
            await task
        assert cleaned.is_set()
    if stage != "generate":
        args["generator"].generate.assert_not_called()


@pytest.mark.parametrize("name", ["rewrite_timeout_seconds", "rag_timeout_seconds"])
@pytest.mark.parametrize("value", [0, -1, float("inf"), float("nan")])
def test_timeout_budgets_are_finite_and_positive(name, value):
    with pytest.raises(ValidationError):
        Settings(**{name: value})


async def test_history_snapshot_precedes_graph_scheduling():
    args = dependencies()
    args["history"] = [{"role": "user", "content": "original"}]
    task = asyncio.create_task(run_rag(**args))
    await asyncio.sleep(0)
    args["history"][0]["content"] = "replacement"
    await task
    call = args["rewrite_client"].chat.completions.create.await_args.kwargs
    assert (
        json.loads(call["messages"][1]["content"])["history"][0]["content"]
        == "original"
    )


async def test_ambient_tracing_is_disabled_during_nodes():
    from langsmith import tracing_context
    from langsmith.utils import tracing_is_enabled

    args = dependencies()

    async def retrieve(request):
        assert not tracing_is_enabled()
        return []

    args["retriever"].retrieve.side_effect = retrieve
    with tracing_context(enabled="local"):
        await run_rag(**args)
        assert tracing_is_enabled()


@pytest.mark.parametrize(
    "values",
    [
        {"question": "bad\x00"},
        {"user_id": "bad\x00"},
        {"history": [{"role": "user", "content": "bad\ud800"}]},
    ],
)
async def test_invalid_database_text_rejected_before_model(values):
    args = dependencies() | values
    with pytest.raises(ValueError):
        await run_rag(**args)
    args["rewrite_client"].chat.completions.create.assert_not_called()


async def test_graph_isolates_parent_callbacks_and_restores_them():
    from unittest.mock import MagicMock

    from langchain_core.runnables.config import var_child_runnable_config
    from langchain_core.tracers.context import collect_runs, tracing_v2_callback_var
    from langchain_core.tracers.langchain import LangChainTracer

    tracer = LangChainTracer(client=MagicMock())
    tracer._persist_run_single = MagicMock()
    tracer._update_run_single = MagicMock()
    parent = MagicMock()
    token = tracing_v2_callback_var.set(tracer)
    config = {"callbacks": [parent]}
    config_token = var_child_runnable_config.set(config)
    try:
        with collect_runs() as collector:
            await run_rag(**dependencies())
        assert tracing_v2_callback_var.get() is tracer
        assert var_child_runnable_config.get() is config
        tracer._persist_run_single.assert_not_called()
        tracer._update_run_single.assert_not_called()
        parent.on_chain_start.assert_not_called()
        assert not collector.traced_runs
    finally:
        var_child_runnable_config.reset(config_token)
        tracing_v2_callback_var.reset(token)
