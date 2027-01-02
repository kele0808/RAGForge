"""Compare lexical variants on the same temporary corpus, without model calls."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from rag.config import settings
from rag.eval.dataset import Dataset, EvaluationInputError, Passage, Question
from rag.eval.runner import evaluate
from rag.retrieve.lexical import LexicalSearcher

DATA = Dataset(
    [Question(question="病假需要什么证明", expected_chunk_ids=["a"])],
    [
        Passage(chunk_id="a", content="病假需提供医院证明"),
        Passage(chunk_id="b", content="采购流程"),
    ],
    "digest",
)


@pytest.mark.parametrize("enabled", [True, False])
async def test_modes_are_paired_regardless_of_default(db_session, monkeypatch, enabled):
    from rag.eval.chinese import compare_chinese

    monkeypatch.setattr(settings, "han_bigram_enabled", enabled)
    result = await compare_chinese(db_session, DATA)
    assert result["dataset_sha256"] == DATA.digest
    assert result["simple"]["lexical_hit_at_50"] == 0
    assert result["enhanced"]["lexical_hit_at_50"] == 1
    assert result["enhanced"]["hybrid"]["mrr_at_10"] == 1
    for mode in ("simple", "enhanced"):
        assert result[mode]["lexical_p95_ms"] >= result[mode]["lexical_median_ms"] >= 0
    assert result["simple_index_bytes"] > 0 and result["additional_index_bytes"] > 0
    for k in (1, 5, 10):
        assert result["changes"][str(k)] == {"gained": [], "lost": []}
    assert await db_session.scalar(text("SELECT to_regclass('pg_temp.chunks')")) is None


async def test_comparison_preserves_callers_transaction_and_discards_own_on_error(
    db_session, monkeypatch
):
    from rag.eval.chinese import compare_chinese

    await db_session.execute(text("SELECT 1"))
    with pytest.raises(EvaluationInputError):
        await compare_chinese(db_session, DATA)
    assert db_session.in_transaction()
    await db_session.rollback()
    monkeypatch.setattr(LexicalSearcher, "search", AsyncMock(side_effect=RuntimeError))
    with pytest.raises(RuntimeError):
        await compare_chinese(db_session, DATA)
    assert await db_session.scalar(text("SELECT to_regclass('pg_temp.chunks')")) is None


async def test_csv_disambiguates_lexical_setting(db_session, monkeypatch):
    from rag.eval.report import FIELDS

    for enabled in (True, False):
        monkeypatch.setattr(settings, "han_bigram_enabled", enabled)
        row = await evaluate(db_session, DATA)
        assert row["han_bigram_enabled"] is enabled
        assert "han_bigram_enabled" in FIELDS


async def test_historical_evaluators_build_temporary_lexical_indexes(
    db_session, monkeypatch
):
    from rag.eval.runner import CharacterEncoder, seed_dataset

    monkeypatch.setattr(settings, "han_bigram_enabled", True)
    await seed_dataset(db_session, DATA, "eval", CharacterEncoder())
    for name in ("eval_simple", "eval_pairs"):
        assert await db_session.scalar(
            text("SELECT to_regclass(:name)"), {"name": "pg_temp." + name}
        )


def test_paired_changes_keep_fixture_line_numbers_across_cutoffs():
    from rag.eval.chinese import _changes
    from rag.eval.metrics import score

    first = score({"a"}, ["a"])
    fifth = score({"a"}, ["b"] * 4 + ["a"])
    miss = score({"a"}, [])
    assert _changes([first, miss], [fifth, first]) == {
        "1": {"gained": [2], "lost": [1]},
        "5": {"gained": [2], "lost": []},
        "10": {"gained": [2], "lost": []},
    }


async def test_definition_comparison_isolated_from_deployment_defaults(
    db_session, monkeypatch
):
    from rag.eval.chinese import compare_chinese

    monkeypatch.setattr(settings, "han_definition_terms_enabled", True)
    data = Dataset(
        [Question(question="DECnet是什么", expected_chunk_ids=["a"])],
        [
            Passage(chunk_id="a", content="DECnet是协议"),
            Passage(chunk_id="b", content="它是什么"),
        ],
        "digest",
    )
    result = await compare_chinese(db_session, data, definition_terms=True)
    assert result["enhanced"]["lexical_hit_at_50"] == 0
    assert result["eligible_definition_queries"] == 1
    assert result["definition"]["lexical_hit_at_50"] == 1
    assert "simple" not in result
