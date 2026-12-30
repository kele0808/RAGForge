"""Pair the same labels with useful and distracting synthetic references."""

from sqlalchemy import text

from rag.eval.dataset import Dataset, Passage, Question
from rag.eval.query_views import compare_views, paired_views


def test_reference_perturbations_only_use_annotated_text():
    assert paired_views("abcdefg", "previous") == {
        "distracting": ("abcdefg", "previous"),
        "split": ("defg", "abc"),
    }


async def test_paired_run_counts_both_strata_and_rolls_back(db_session):
    data = Dataset(
        [Question(question=q, expected_chunk_ids=[q]) for q in ("alpha", "bravo")],
        [Passage(chunk_id=q, content=q) for q in ("alpha", "bravo")],
        "digest",
    )
    result = await compare_views(db_session, data)
    for kind in ["distracting", "split"]:
        for k in (1, 8):
            row = result[kind][str(k)]
            assert row["planned"] == row["joined"] + row["gained"] - row["lost"]
            assert 0 <= row["planned"] <= 2
    assert await db_session.scalar(text("SELECT to_regclass('pg_temp.chunks')")) is None
