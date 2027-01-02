"""Exercise real SQL, including the query-time ACL and expression index."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from rag.config import settings
from rag.retrieve.lexical import LexicalSearcher
from rag.store.models import Document
from rag.store.repository import NewChunk, Repository


async def _insert(session, content, **overrides):
    fields = {"source": "policy.md", "owner_id": "alice", "status": "ready"}
    doc = Document(**(fields | overrides))
    await Repository(session).insert_document(
        doc, [NewChunk(content, 0, [0.1] * settings.embedding_dim)]
    )


@pytest.mark.parametrize(
    "body",
    [
        "病假需要证明。病假",
        "病，假 病\n假 A病5假",
        "㐀䶿一鿿𠀀甲",
        " || ! & ' : * ",
    ],
)
async def test_index_and_query_agree_on_terms(db_session, body):
    from rag.retrieve.chinese import han_bigrams

    terms = await db_session.scalar(
        text("SELECT tsvector_to_array(public.rag_han_bigrams_v1(:body))"),
        {"body": body},
    )
    assert sorted(terms) == sorted(han_bigrams(body))


def test_query_budget_only_includes_distinct_adjacent_han():
    from rag.retrieve.chinese import han_bigrams

    assert han_bigrams("病假病假。病 假 | !证明:*") == ("病假", "假病", "证明")
    assert han_bigrams("病9假，a 𠀀药") == ()
    body = "".join(chr(0x4E00 + i) for i in range(100))
    terms = han_bigrams(body)
    assert len(set(terms)) == len(terms) == 32
    assert (terms[0], terms[-1]) == (body[:2], body[-2:])


async def test_acl_precedes_limit_and_rollback_uses_simple(db_session, monkeypatch):
    query = "病假需要什么证明"
    for fields in [
        {"owner_id": "bob"},
        {"status": "pending"},
        {"deleted_at": datetime.now(UTC)},
    ]:
        await _insert(db_session, query, **fields)
    body = "病假超过三天需要医院证明。"
    await _insert(db_session, body)
    for enabled in (False, True):
        monkeypatch.setattr(settings, "han_bigram_enabled", enabled)
        hits = await LexicalSearcher(db_session).search(query, user_id="alice", top_k=1)
        assert [h.content for h in hits] == ([body] if enabled else [])


async def test_simple_then_distinct_coverage_without_repetition_bias(db_session):
    for body in (
        "病假证明",
        "病假病假病假",
        "请提供病假材料和证明",
        "病假条",
        "病，假",
    ):
        await _insert(db_session, body)
    searcher = LexicalSearcher(db_session, han_bigrams=True)
    hits = await searcher.search("病假证明", user_id="alice")
    assert [h.content for h in hits[:2]] == ["病假证明", "请提供病假材料和证明"]
    assert len(hits) == 4
    assert hits[0].score > hits[1].score > hits[2].score == hits[3].score
    assert hits[2].chunk_id < hits[3].chunk_id


@pytest.mark.parametrize("query", ["ADX-156", "invoice", "病"])
async def test_no_pairs_preserves_original_route(db_session, query):
    await _insert(db_session, "ADX-156 invoice 病")
    await _insert(db_session, "ADX-157 XXX-156 invoices 病例")
    for enabled in (True, False):
        hits = await LexicalSearcher(db_session, han_bigrams=enabled).search(
            query, user_id="alice"
        )
        assert [h.content for h in hits] == ["ADX-156 invoice 病"]


async def test_expression_index_is_available_for_bitmap_or(db_session, monkeypatch):
    # Isolate index eligibility on this tiny table. Explain the real bound SQL
    # with its document join, visibility predicate, scoring and limit intact.
    await _insert(db_session, "病假应当提供医院证明")
    await db_session.execute(text("SET LOCAL enable_seqscan=off"))
    await db_session.execute(text("SET LOCAL enable_nestloop=off"))
    connection = await db_session.connection()
    execute = db_session.execute
    plans = []

    async def explain(statement):
        compiled = statement.compile(dialect=connection.dialect)
        parameters = tuple(compiled.params[key] for key in compiled.positiontup)
        rows = await connection.exec_driver_sql("EXPLAIN " + str(compiled), parameters)
        plans.extend(rows.scalars())
        return await execute(statement)

    monkeypatch.setattr(db_session, "execute", explain)
    hits = await LexicalSearcher(db_session, han_bigrams=True).search(
        "病假需要什么证明", user_id="alice", top_k=1
    )
    assert len(hits) == 1
    assert "ix_chunks_han_bigrams_v1" in "\n".join(plans)


async def test_coverage_score_is_fraction_of_distinct_pairs(db_session):
    await _insert(db_session, "病假申请")
    await _insert(db_session, "病假病假")
    hits = await LexicalSearcher(db_session, han_bigrams=True).search(
        "病假申请通知", user_id="alice"
    )
    assert [hit.score for hit in hits] == pytest.approx([3 / 5, 1 / 5])


async def test_documents_keep_unsampled_pairs_and_updates_replace_index_entries(
    db_session,
):
    from rag.retrieve.chinese import han_bigrams

    body = "".join(chr(0x4E00 + i) for i in range(100))
    await _insert(db_session, body)
    terms = await db_session.scalar(
        text("SELECT tsvector_to_array(public.rag_han_bigrams_v1(content)) FROM chunks")
    )
    assert len(terms) == 99
    unsampled = next(term for term in terms if term not in han_bigrams(body))
    searcher = LexicalSearcher(db_session, han_bigrams=True)
    hits = await searcher.search(unsampled, user_id="alice")
    assert [hit.content for hit in hits] == [body]
    await db_session.execute(
        text("""
        UPDATE chunks SET content = '采购流程', tsv = to_tsvector('simple', '采购流程')
        WHERE id = :chunk_id
    """),
        {"chunk_id": hits[0].chunk_id},
    )
    assert not await searcher.search(unsampled, user_id="alice")
    assert await searcher.search("采购", user_id="alice")


@pytest.mark.parametrize("term", ["DECnet", "Internet2"])
async def test_definition_requires_whole_term_before_limit(
    db_session, monkeypatch, term
):
    for noise in [
        "它是什么",
        term + "X是什么",
        term + "-v2",
        term + "_2",
        term + ".3",
        "x" + term,
    ]:
        await _insert(db_session, noise)
    await _insert(db_session, term + "是什么", owner_id="bob")
    query = term + "是什么？"
    legacy = LexicalSearcher(db_session, han_bigrams=True, definition_terms=False)
    assert "它是什么" in [
        h.content for h in await legacy.search(query, user_id="alice")
    ]
    monkeypatch.setattr(settings, "han_bigram_enabled", True)
    monkeypatch.setattr(settings, "han_definition_terms_enabled", True)
    guarded = LexicalSearcher(db_session)
    assert await guarded.search(query, user_id="alice") == []
    body = term.swapcase() + "是协议。"
    await _insert(db_session, body)
    for limit in (1, 50):
        assert [
            h.content for h in await guarded.search(query, user_id="alice", top_k=limit)
        ] == [body]
    plain = LexicalSearcher(db_session, han_bigrams=False, definition_terms=True)
    assert await plain.search(query, user_id="alice") == []


def test_definition_grammar_never_accepts_identifiers_or_query_operators():
    from rag.retrieve.chinese import definition_term

    assert definition_term("  MySQL8 是什么? ") == "mysql8"
    for query in [
        "AX-01是什么",
        "X 是什么",
        "SQL:*是什么",
        "A | B是什么",
        "SQL\n是什么",
        "请问SQL是什么",
        "a" * 65 + "是什么",
        "版本2是什么",
    ]:
        assert definition_term(query) is None
