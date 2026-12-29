"""Context expansion must never trust stale content or caller-supplied ownership."""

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
