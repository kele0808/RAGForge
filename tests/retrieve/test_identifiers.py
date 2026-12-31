"""The query planner, stored index and evidence check must agree on boundaries."""

import pytest
from sqlalchemy import text

from rag.retrieve.lexical import LexicalSearcher
from rag.store.repository import NewChunk, Repository


async def test_exact_route_handles_mixed_script_and_crossed_tokens(db_session):
    repo = Repository(db_session)
    for owner in ["alice", "bob", "alice"]:
        doc = await repo.create_document(
            owner_id=owner,
            source="cases",
            chunks=[
                NewChunk(value, index, [1.0] * 1536)
                for index, value in enumerate(
                    ["订单adx-157已退款", "ADX-156 和 XYZ-157", "ADX-157.1", "ADX-1570"]
                )
            ],
        )
    await repo.soft_delete(doc, owner_id="alice")
    hits = await LexicalSearcher(db_session).search("ADX-157", user_id="alice", top_k=8)
    assert [h.content for h in hits] == ["订单adx-157已退款"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("单号adX-0001和XYZ-1。", ["ADX-0001", "XYZ-1"]),
        ("FOO-ADM-1 A-1-A X-2.1 _X-3 a-9a", []),
        ("a-1、A-1，A-01. B-2!", ["A-1", "A-01", "B-2"]),
        ("-5% 2026-12-29 直接问句 X-１２", []),
        ("A-1.2 B-2.doc C-4_", []),
    ],
)
async def test_sql_and_application_agree(db_session, value, expected):
    from rag.domain.identifiers import identifiers

    stored = await db_session.scalar(
        text("SELECT public.rag_identifiers_v1(:value)"), {"value": value}
    )
    assert list(identifiers(value)) == list(dict.fromkeys(stored)) == expected


async def test_expression_index_is_usable(db_session):
    await db_session.execute(text("SET LOCAL enable_seqscan=off"))
    plan = await db_session.scalars(
        text(
            "EXPLAIN SELECT id FROM chunks WHERE public.rag_identifiers_v1(content) @> ARRAY['ADX-157']"
        )
    )
    assert "ix_chunks_identifiers_v1" in "\n".join(plan)
