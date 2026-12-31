"""Context expansion must never trust stale content or caller-supplied ownership."""

from dataclasses import replace
from unittest.mock import patch
from uuid import UUID

from sqlalchemy import update

from rag.models.document import Document
from rag.retrieve.context import ContextReader
from rag.store.repository import NewChunk, Repository
from rag.types import ChunkHit


async def test_one_lookup_keeps_rank_then_source_order_and_rechecks_visibility(
    db_session,
):
    repo = Repository(db_session)

    async def seed(owner):
        doc = await repo.create_document(
            owner_id=owner,
            source="doc",
            chunks=[
                NewChunk(text, i, [1.0] * 1536, page, parent, i, version)
                for i, (text, page, parent, version) in enumerate(
                    [
                        ("条件", 1, 0, "structure-v1"),
                        ("例外", 1, 0, "structure-v1"),
                        ("另一页", 2, 0, "structure-v1"),
                        ("另一段", 1, 1, "structure-v1"),
                        ("异版本", 1, 0, "semantic-v1"),
                        ("旧版", None, None, None),
                        ("旧版二", None, None, None),
                    ]
                )
            ],
        )
        rows = await repo.get_chunks_by_document(doc)
        return [ChunkHit(str(c.id), str(doc), "stale", "lie", 9, 0.7) for c in rows]

    alice = await seed("alice")
    bob = await seed("bob")
    reader = ContextReader(db_session)
    seeds = [bob[1], alice[5], alice[1], alice[0], alice[1]]
    groups = await reader.expand(seeds, user_id="alice")
    assert [[c.content for c in group] for group in groups] == [
        ["旧版"],
        ["条件", "例外"],
    ]
    assert groups[1][0].page == 1 and groups[1][0].source == "doc"
    await db_session.rollback()
    alice_id = UUID(alice[0].document_id)
    await repo.soft_delete(alice_id, owner_id="alice")
    assert await reader.expand(seeds, user_id="alice") == []
    await db_session.execute(
        update(Document)
        .where(Document.id == alice_id)
        .values(deleted_at=None, owner_id="bob")
    )
    assert await reader.expand(seeds, user_id="alice") == []


async def test_preexisting_hard_cut_cannot_make_shorter_identifier_citable(db_session):
    repo = Repository(db_session)
    doc = await repo.create_document(
        owner_id="a",
        source="legacy",
        chunks=[
            NewChunk("文" * 793 + "ADX-157", 0, [1.0] * 1536, 1, 0, 0, "structure-v1"),
            NewChunk("0退款", 1, [1.0] * 1536, 1, 1, 800, "structure-v1"),
            NewChunk("ADX-157 真正的编号", 2, [1.0] * 1536, 1, 2, 900, "structure-v1"),
        ],
    )
    rows = await repo.get_chunks_by_document(doc)
    seeds = [ChunkHit(str(r.id), str(doc), r.content, "legacy", 1, 1) for r in rows]
    groups = await ContextReader(db_session).expand(
        seeds, user_id="a", verify_identifiers=True
    )
    assert [c.content for group in groups for c in group] == [
        "0退款",
        "ADX-157 真正的编号",
    ]


async def test_ambiguous_legacy_boundary_fails_closed_without_query_error(db_session):
    repo = Repository(db_session)
    doc = await repo.create_document(
        owner_id="a",
        source="legacy",
        chunks=[
            NewChunk("文" * 793 + "ADX-157", 0, [1.0] * 1536),
            NewChunk("1", 1, [1.0] * 1536),
            NewChunk("2", 1, [1.0] * 1536),
        ],
    )
    row = (await repo.get_chunks_by_document(doc))[0]
    seed = ChunkHit(str(row.id), str(doc), row.content, "legacy", None, 1)
    assert (
        await ContextReader(db_session).expand(
            [seed], user_id="a", verify_identifiers=True
        )
        == []
    )


async def test_snapshot_recheck_is_batched_and_compares_all_fields(db_session):

    repo = Repository(db_session)
    doc = await repo.create_document(
        owner_id="alice",
        source="doc",
        chunks=[NewChunk(name, i, [1.0] * 1536) for i, name in enumerate(("A", "B"))],
    )
    hits = [
        ChunkHit(str(row.id), str(doc), row.content, "doc", None, 0.7)
        for row in await repo.get_chunks_by_document(doc)
    ]
    reader = ContextReader(db_session)
    with patch.object(db_session, "execute", wraps=db_session.execute) as execute:
        assert await reader.matches_snapshot([], user_id="alice")
        execute.assert_not_called()
        assert await reader.matches_snapshot(hits, user_id="alice")
        execute.assert_awaited_once()
    for changed in (
        {"source": "old"},
        {"page": 7},
        {"document_id": "other"},
        {"content": "old"},
    ):
        stale = replace(hits[0], **changed)
        assert not await reader.matches_snapshot([stale, *hits], user_id="alice")
    assert not await reader.matches_snapshot(hits, user_id="bob")
