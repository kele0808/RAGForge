import asyncio
from threading import Event
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from rag.config import Settings, settings
from rag.domain import ChunkHit, RetrieveRequest
from rag.retrieve import service as service_module
from rag.retrieve.rerank import FakeReranker
from rag.retrieve.service import RetrieveService

FIRST = ChunkHit("1", "a", "menu", "a.md", None, 0.9)
SECOND = ChunkHit("2", "b", "leave", "b.md", None, 0.2)
REQUEST = RetrieveRequest("alice", "leave", top_k=1)


@pytest.fixture(autouse=True)
def isolated_rerank_budget(monkeypatch):
    """Use a fresh process budget independent of developer environment settings."""
    monkeypatch.setattr(settings, "rerank_candidates", 50)
    monkeypatch.setattr(settings, "rerank_reuse_exact_scores", True)
    monkeypatch.setattr(settings, "rerank_max_concurrency", 2)
    monkeypatch.setattr(settings, "rerank_timeout_seconds", 2.0)
    monkeypatch.setattr(service_module, "_pool", None)
    yield
    if service_module._pool is not None:
        service_module._pool._executor.shutdown()


def service(ranker):
    lexical = Mock(search=AsyncMock(return_value=[FIRST, SECOND]))
    vector = Mock(search=AsyncMock(return_value=[FIRST]))
    return RetrieveService(lexical, vector, ranker)


async def test_rerank_after_candidate_limit_before_top_k(monkeypatch):
    monkeypatch.setattr(settings, "rerank_candidates", 2)
    svc = service(FakeReranker())
    svc.vector.search.return_value = [
        FIRST,
        ChunkHit("3", "c", "leave", "c.md", None, 0.9),
    ]
    hits = await svc.retrieve(REQUEST, recall_k=3)
    assert [(hit.chunk_id, hit.score) for hit in hits] == [("2", 1.0)]
    for searcher in (svc.lexical, svc.vector):
        searcher.search.assert_awaited_once_with("leave", user_id="alice", top_k=3)
    monkeypatch.setattr(settings, "rerank_candidates", 1)
    assert (await svc.retrieve(REQUEST))[0].score == 2 / 61


async def test_failure_keeps_rrf_and_redacts_exception(caplog):
    ranker = Mock()
    ranker.rerank.side_effect = RuntimeError("private text")
    hits = await service(ranker).retrieve(REQUEST)
    assert [(hit.chunk_id, hit.score) for hit in hits] == [("1", 2 / 61)]
    assert "RuntimeError" in caplog.text and "private text" not in caplog.text
    assert caplog.records[-1].levelname == "WARNING"


async def test_acl_failure_propagates():
    ranker = Mock()
    svc = service(ranker)
    svc.vector.search.side_effect = PermissionError
    with pytest.raises(PermissionError):
        await svc.retrieve(REQUEST)
    ranker.rerank.assert_not_called()


async def test_shared_session_is_never_used_concurrently():
    svc = service(FakeReranker())
    svc.vector.session = svc.lexical.session
    busy = False

    async def search(*args, **kwargs):
        nonlocal busy
        assert not busy
        busy = True
        await asyncio.sleep(0)
        busy = False
        return [FIRST]

    svc.lexical.search.side_effect = svc.vector.search.side_effect = search
    assert (await svc.retrieve(REQUEST))[0].chunk_id == "1"


@pytest.mark.parametrize(
    "name", ["rerank_candidates", "rerank_max_concurrency", "rerank_timeout_seconds"]
)
def test_positive_budgets(name):
    with pytest.raises(ValidationError):
        Settings(**{name: 0})


async def test_timeout_and_cancel_hold_slots_until_workers_finish(monkeypatch, caplog):
    monkeypatch.setattr(settings, "rerank_timeout_seconds", 0.15)
    release = Event()
    started = [Event(), Event()]

    def blocking_ranker(index):
        def block(query, hits):
            started[index].set()
            release.wait(3)
            return hits

        return Mock(rerank=block)

    tasks = [
        asyncio.create_task(service(blocking_ranker(i)).retrieve(REQUEST))
        for i in range(2)
    ]
    try:
        for event in started:
            assert await asyncio.to_thread(event.wait, 1)
        tasks[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await tasks[0]
        assert (await tasks[1])[0].score == 2 / 61
        assert "TimeoutError" in caplog.text
        ranker = Mock()
        assert (await service(ranker).retrieve(REQUEST))[0].score == 2 / 61
        ranker.rerank.assert_not_called()
        assert "capacity" in caplog.text
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)

    async with asyncio.timeout(1):
        while (await service(FakeReranker()).retrieve(REQUEST))[0].chunk_id != "2":
            await asyncio.sleep(0.01)


async def test_recall_failure_drains_sibling_before_session_cleanup():
    started = asyncio.Event()
    cleaned = asyncio.Event()

    async def fail(*args, **kwargs):
        await started.wait()
        raise PermissionError

    async def slow(*args, **kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    svc = service(FakeReranker())
    svc.lexical.search.side_effect = fail
    svc.vector.search.side_effect = slow
    with pytest.raises(PermissionError):
        await svc.retrieve(REQUEST)
    assert cleaned.is_set()


@pytest.mark.parametrize("reason", ["error", "timeout", "capacity", None])
async def test_request_scoped_fallback(monkeypatch, reason):
    trace = service_module.RetrievalTrace()
    ranker = Mock()
    ranker.rerank.return_value = [FIRST, SECOND]
    if reason == "capacity":
        monkeypatch.setattr(settings, "rerank_max_concurrency", 1)
        assert service_module._rerank_pool()._slots.acquire(blocking=False)
    elif reason:
        ranker.rerank.side_effect = TimeoutError if reason == "timeout" else ValueError
    await service(ranker).retrieve(REQUEST, trace=trace)
    assert trace.fallback_reason == reason
    assert service_module.RetrievalTrace().fallback_reason is None


async def test_explicitly_disabled_reranking_preserves_rrf_and_limit():
    trace = service_module.RetrievalTrace()
    hits = await service(None).retrieve(REQUEST, trace=trace)
    assert [hit.chunk_id for hit in hits] == ["1"]
    assert trace.fallback_reason is None


async def test_duplicate_body_trace_and_complete_fallback(monkeypatch):
    from dataclasses import replace

    from rag.retrieve.rerank import CrossEncoderReranker

    trace = service_module.RetrievalTrace()
    ranker = CrossEncoderReranker("unused")
    model = Mock()
    model.predict.return_value = [float("nan"), 1.0]
    monkeypatch.setattr(ranker, "_model", model)
    svc = service(ranker)
    svc.lexical.search.return_value = [
        FIRST,
        replace(FIRST, chunk_id="3", page=2),
        SECOND,
    ]
    request = replace(REQUEST, top_k=3)
    hits = await svc.retrieve(request, trace=trace)
    assert [h.chunk_id for h in hits] == ["1", "3", "2"]
    assert trace.fused_hits == 3 and trace.distinct_passages == 2
    assert trace.fallback_reason == "error"
    svc.reranker = None
    assert await svc.retrieve(request) == hits
    await svc.retrieve(replace(request, top_k=0), trace=trace)
    assert trace.distinct_passages == 0


async def test_repeated_high_scores_do_not_displace_another_target(monkeypatch):
    from dataclasses import replace

    from rag.retrieve.rerank import CrossEncoderReranker

    ranker = CrossEncoderReranker("unused")
    model = Mock()
    model.predict.side_effect = lambda pairs: [float(t == "AX-01") for _, t in pairs]
    monkeypatch.setattr(ranker, "_model", model)
    svc = service(ranker)
    svc.lexical.search.return_value = [
        replace(FIRST, content="AX-01"),
        replace(FIRST, chunk_id="3", content="AX-01"),
        replace(SECOND, content="AX-02"),
    ]
    svc.vector.search.return_value = []
    trace = service_module.RetrievalTrace()
    hits = await svc.retrieve(
        RetrieveRequest("alice", "AX-01 和 AX-02", top_k=2), trace=trace
    )
    assert [hit.chunk_id for hit in hits] == ["1", "2"]
    assert trace.rerank == "success"
    assert len(model.predict.call_args.args[0]) == 2
