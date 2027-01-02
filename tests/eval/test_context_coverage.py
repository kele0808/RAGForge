"""Coverage requires the correct source interval, not a matching answer string."""

from rag.domain import ChunkHit
from rag.eval.context_coverage import Span, benchmark, covered


def test_location_and_document_must_match():
    target = Span("d", 20, 24)
    hit = ChunkHit("id", "d", "test", "x", None, 1)
    assert covered(target, [hit], {"id": 20})
    assert not covered(target, [hit], {"id": 19})
    assert not covered(Span("other", 20, 24), [hit], {"id": 20})
    assert not covered(target, [], {"id": 20})


async def test_parent_can_restore_absent_span_on_same_snapshot(db_session, monkeypatch):
    from rag.config import settings

    monkeypatch.setattr(settings, "semantic_chunking", False)
    text = "关键字。" * 100 + "范围。" * 80
    result = await benchmark(
        db_session, [text], [("关键字", Span("0", 400, 402))], top_k=1
    )
    assert result["child_hits"] == 0 and result["parent_hits"] == 1
    assert result["parent_mean_bytes"] > result["child_mean_bytes"]


async def test_budget_sweep_shares_ranking_and_expansion(db_session, monkeypatch):
    from rag.config import settings
    from rag.retrieve.context import ContextReader
    from rag.retrieve.service import RetrieveService

    calls = []
    for cls, method in [(RetrieveService, "retrieve"), (ContextReader, "expand")]:
        original_method = getattr(cls, method)

        async def counted(*args, original=original_method, **kwargs):
            calls.append(original.__name__)
            return await original(*args, **kwargs)

        monkeypatch.setattr(cls, method, counted)

    monkeypatch.setattr(settings, "context_max_bytes", 32768)
    monkeypatch.setattr(settings, "semantic_chunking", False)
    result = await benchmark(
        db_session,
        ["关键字。" * 100 + "范围。" * 80],
        [("关键字", Span("0", 400, 402))],
        top_k=1,
        budgets=(1, 30000),
    )
    assert calls == ["retrieve", "expand"] and settings.context_max_bytes == 32768
    small, large = result["parent_budgets"]
    assert small == {
        "budget": 1,
        "hits": 0,
        "gained": 0,
        "lost": 1,
        "empty": 1,
        "mean_bytes": 0,
        "p95_bytes": 0,
    }
    assert large["hits"] == 1 and large["gained"] == large["lost"] == 0
    assert large["mean_bytes"] == large["p95_bytes"] == result["parent_mean_bytes"]
    assert not db_session.in_transaction()


async def test_invalid_budgets_fail_before_sql(db_session):
    import pytest

    from rag.config import settings

    for budgets in [
        (0,),
        (-1,),
        (1, 1),
        (True,),
        (settings.context_max_bytes,),
        tuple(range(1, 18)),
    ]:
        with pytest.raises(ValueError, match="budget"):
            await benchmark(
                db_session, ["a"], [("q", Span("0", 0, 1))], budgets=budgets
            )
    assert not db_session.in_transaction()


def test_nearest_rank_includes_empty_packs_without_using_the_maximum():
    from rag.eval.context_coverage import _Budget

    trial = _Budget(4096, sizes=[0, *range(1, 19), 4096])
    report = trial.report()
    assert report["p95_bytes"] == 18
    assert report["empty"] == 1
    assert report["mean_bytes"] == round((171 + 4096) / 20)
