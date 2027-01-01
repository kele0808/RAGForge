"""Integration checks with tiny synthetic inputs. The benchmark stays outside CI."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from rag.eval.dataset import Dataset, Passage, Question
from rag.eval.runner import CharacterEncoder, evaluate
from rag.retrieve.service import RetrieveService

DATA = Dataset(
    [Question(question="请假制度", expected_chunk_ids=["a"])],
    [Passage(chunk_id="a", content="请假制度"), Passage(chunk_id="b", content="采购")],
    "test",
)


async def test_evaluation_is_repeatable_and_leaves_no_rows(db_session):
    for _ in range(2):
        row = await evaluate(db_session, DATA, user_id="evaluator")
        assert row["hit_at_1"] == row["recall_at_10"] == row["mrr_at_10"] == 1
        assert row["fallback_count"] == 0
        assert row["rerank_model"] == "disabled"
        assert (
            await db_session.scalar(text("SELECT to_regclass('pg_temp.chunks')"))
            is None
        )
        assert await db_session.scalar(text("SELECT count(*) FROM public.chunks")) == 0
        await db_session.rollback()


async def test_retrieval_failure_discards_temp_tables(db_session, monkeypatch):
    monkeypatch.setattr(
        RetrieveService, "retrieve", AsyncMock(side_effect=RuntimeError)
    )
    with pytest.raises(RuntimeError):
        await evaluate(db_session, DATA, user_id="evaluator")
    assert (
        await db_session.scalar(text("SELECT to_regclass('pg_temp.documents')")) is None
    )


@pytest.mark.parametrize("options", [{"top_k": 9}, {"recall_k": 5}, {"user_id": " "}])
async def test_invalid_budgets_fail_before_sql(options):
    with pytest.raises(ValueError):
        await evaluate(None, DATA, **options)


async def test_character_vectors_are_stable_and_nonzero():
    a, b, c = await CharacterEncoder().embed_text(["假", "假", "采购"])
    assert len(a) == 1536 and a == b and a != c and any(a)


async def test_tied_ranking_independent_of_insert_order(db_session):
    passages = [Passage(chunk_id=k, content="equal") for k in ("a", "b")]
    values = []
    for order in (passages, passages[::-1]):
        data = Dataset(
            [Question(question="equal", expected_chunk_ids=["a"])], order, "test"
        )
        values.append((await evaluate(db_session, data))["mrr_at_10"])
    assert values[0] == values[1]


async def test_requested_ranker_failure_counted_once(db_session, monkeypatch):
    from rag.retrieve.rerank import CrossEncoderReranker

    def fail(*args):
        raise RuntimeError

    monkeypatch.setattr(CrossEncoderReranker, "_score", fail)
    row = await evaluate(db_session, DATA, rerank=True)
    assert row["fallback_count"] == 1 and row["rerank_model"] != "disabled"


async def test_openai_requires_explicit_opt_in_and_embeds_both_sides(
    db_session, monkeypatch
):
    from unittest.mock import MagicMock

    from rag.eval import runner

    monkeypatch.setattr(
        runner.settings, "model_egress_allowed", frozenset({"evaluation"})
    )
    monkeypatch.setattr(runner.settings, "openai_api_key", "test-key")
    factory = MagicMock()
    factory.return_value.close = AsyncMock()
    monkeypatch.setattr(runner, "AsyncOpenAI", factory)
    await evaluate(db_session, DATA)
    factory.assert_not_called()
    embed = AsyncMock(side_effect=CharacterEncoder().embed_text)
    monkeypatch.setattr(runner.Embedder, "embed_text", embed)
    row = await evaluate(db_session, DATA, openai=True)
    assert row["embedding_model"] == "text-embedding-3-small"
    assert [c.args[0] for c in embed.await_args_list] == [
        ["请假制度", "采购"],
        ["请假制度"],
    ]
    factory.return_value.close.assert_awaited_once()


async def test_paid_mode_rejects_empty_key_before_sql(monkeypatch):
    from rag.config import settings

    monkeypatch.setattr(settings, "openai_api_key", "")
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        await evaluate(None, DATA, openai=True)


async def test_same_owner_public_passage_is_invisible_and_preserved(db_session):
    from sqlalchemy import select

    from rag.store.models import Chunk
    from rag.store.repository import NewChunk, Repository

    vector = (await CharacterEncoder().embed_text(["private"]))[0]
    repo = Repository(db_session)
    await repo.create_document(
        source="business", owner_id="evaluator", chunks=[NewChunk("private", 0, vector)]
    )
    data = Dataset(
        [Question(question="private", expected_chunk_ids=["a"])],
        [DATA.passages[0]],
        "test",
    )
    assert (await evaluate(db_session, data))["hit_at_1"] == 1
    assert (await db_session.scalars(select(Chunk.content))).all() == ["private"]


async def test_business_permissions_do_not_authorize_paid_evaluation(monkeypatch):
    from unittest.mock import Mock

    from rag.eval import runner

    monkeypatch.setattr(runner.settings, "openai_api_key", "offline")
    monkeypatch.setattr(
        runner.settings,
        "model_egress_allowed",
        frozenset({"document_embedding", "query_embedding"}),
    )
    factory = Mock()
    monkeypatch.setattr(runner, "AsyncOpenAI", factory)
    with pytest.raises(runner.EvaluationInputError, match="evaluation"):
        await evaluate(Mock(in_transaction=lambda: False), DATA, openai=True)
    factory.assert_not_called()


async def test_reviewed_deployment_retains_temporary_evaluation_only(
    db_session, monkeypatch
):
    from sqlalchemy import select

    from rag.config import settings
    from rag.retrieve.acl import visible_clause
    from rag.store.models import Document

    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")
    db_session.add(Document(source="unreviewed", owner_id="evaluator", status="ready"))
    await db_session.commit()
    result = await evaluate(db_session, DATA, user_id="evaluator")
    assert result["hit_at_1"] == 1
    assert (
        await db_session.scalar(
            select(Document.id).where(visible_clause("evaluator", db_session))
        )
        is None
    )
