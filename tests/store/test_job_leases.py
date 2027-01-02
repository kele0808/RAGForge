"""Only the current worker generation can spend or publish."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from rag.store.jobs import LeaseLost, authorize_batch, claim_job


@pytest.fixture
async def pending(db_session, register_source):
    actor, job = uuid4(), uuid4()
    await db_session.execute(
        text("INSERT INTO principals VALUES (:actor,:tenant,'tester',true)"),
        {"actor": actor, "tenant": uuid4()},
    )
    registration = await register_source(actor)
    await db_session.execute(
        text("""
        INSERT INTO ingestion_jobs(id,principal_id,registration_id,key_digest)
        VALUES (:id,:actor,:registration,repeat('a',64))
    """),
        {"id": job, "actor": actor, "registration": registration},
    )
    await db_session.commit()
    return job


async def expire(session):
    await session.execute(
        text(
            "UPDATE ingestion_jobs SET lease_until=clock_timestamp()-interval '1 minute'"
        )
    )
    await session.commit()


async def test_expired_worker_loses_authority(db_session, pending):
    first = await claim_job(db_session)
    assert first.id == pending and first.attempt == 1
    assert await claim_job(db_session) is None
    await expire(db_session)
    second = await claim_job(db_session)
    assert second.attempt == 2
    with pytest.raises(LeaseLost):
        await authorize_batch(db_session, first)
    await authorize_batch(db_session, second)
    await expire(db_session)
    assert await claim_job(db_session) is None
    assert (
        await db_session.scalar(text("SELECT state FROM ingestion_jobs")) == "uncertain"
    )


async def test_unpaid_expiry_has_attempt_ceiling(db_session, pending):
    for attempt in range(1, 4):
        assert (await claim_job(db_session)).attempt == attempt
        await expire(db_session)
    assert await claim_job(db_session) is None
    assert await db_session.scalar(text("SELECT state FROM ingestion_jobs")) == "failed"


async def test_locked_receipt_does_not_block_claim(db_session, pending):
    import asyncio

    from sqlalchemy.ext.asyncio import AsyncSession

    await db_session.execute(
        text("SELECT FROM ingestion_jobs WHERE id=:job FOR UPDATE"), {"job": pending}
    )
    async with AsyncSession(db_session.bind) as other, asyncio.timeout(2):
        assert await claim_job(other) is None
    await db_session.rollback()
    assert (await claim_job(db_session)).id == pending


async def test_cancelled_worker_cannot_authorize(db_session, pending):
    lease = await claim_job(db_session)
    await db_session.execute(
        text("UPDATE ingestion_jobs SET state='cancelled',lease_until=NULL")
    )
    await db_session.commit()
    with pytest.raises(LeaseLost):
        await authorize_batch(db_session, lease)
    assert await db_session.scalar(text("SELECT batches FROM ingestion_jobs")) == 0


async def test_atomic_completion_fenced_after_takeover(db_session, pending):
    from rag.store.jobs import publish
    from rag.store.repository import NewChunk

    stale = await claim_job(db_session)
    await expire(db_session)
    live = await claim_job(db_session)
    chunks = [NewChunk(content="ok", chunk_index=0, embedding=[1.0] * 1536)]
    await authorize_batch(db_session, live)
    with pytest.raises(LeaseLost):
        await publish(db_session, stale, "file.md", chunks)
    assert await db_session.scalar(text("SELECT count(*) FROM documents")) == 0
    await db_session.rollback()
    await publish(db_session, live, "file.md", chunks)
    assert (
        await db_session.scalar(
            text("""
        SELECT count(*) FROM ingestion_jobs j JOIN documents d ON j.document_id=d.id
        JOIN chunks c ON c.document_id=d.id WHERE j.state='ready'
        AND j.principal_id=d.principal_id AND d.status='ready'
    """)
        )
        == 1
    )


async def test_worker_does_not_consume_another_bucket(db_session, pending, monkeypatch):
    from rag.config import settings

    monkeypatch.setattr(settings, "ingestion_bucket", "other-archive")
    assert await claim_job(db_session) is None
    assert await db_session.scalar(text("SELECT attempt FROM ingestion_jobs")) == 0


async def test_revoked_before_dispatch(db_session, pending):
    lease = await claim_job(db_session)
    await db_session.execute(
        text("UPDATE ingestion_sources SET revoked_at=clock_timestamp()")
    )
    await db_session.commit()
    with pytest.raises(LeaseLost):
        await authorize_batch(db_session, lease)
    assert await db_session.scalar(text("SELECT batches FROM ingestion_jobs")) == 0


async def test_float32_underflow_cannot_publish(db_session, pending):
    from rag.store.jobs import publish
    from rag.store.repository import NewChunk

    lease = await claim_job(db_session)
    await authorize_batch(db_session, lease)
    chunks = [NewChunk(content="invalid", chunk_index=0, embedding=[1e-60] * 1536)]
    with pytest.raises(ValueError, match="vector"):
        await publish(db_session, lease, "file.md", chunks)


async def test_registration_is_immutable_even_for_reviewer(db_session, pending):
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError, match="Immutable approval"):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "UPDATE ingestion_sources SET source='different.md',revoked_at=now()"
                )
            )
    await db_session.execute(
        text("UPDATE ingestion_sources SET revoked_at=clock_timestamp()")
    )
    with pytest.raises(DBAPIError, match="Immutable approval"):
        async with db_session.begin_nested():
            await db_session.execute(
                text("UPDATE ingestion_sources SET revoked_at=NULL")
            )


async def test_batch_reference_cannot_be_replaced_or_rewound(db_session, pending):
    from sqlalchemy.exc import DBAPIError

    lease = await claim_job(db_session)
    first = await authorize_batch(db_session, lease)
    assert first is not None
    for change in ["batches=0", "batches=3", "batch_refs=ARRAY[gen_random_uuid()]"]:
        with pytest.raises(DBAPIError):
            async with db_session.begin():
                await db_session.execute(text(f"UPDATE ingestion_jobs SET {change}"))
    assert await db_session.scalar(text("SELECT batch_refs FROM ingestion_jobs")) == [
        first
    ]


async def test_batch_reservation_and_reference_roll_back_together(db_session, pending):
    lease = await claim_job(db_session)
    async with db_session.begin():
        async with db_session.begin_nested() as savepoint:
            rolled_back = await db_session.scalar(
                text("""
                UPDATE ingestion_jobs SET batches=batches+1 RETURNING batch_refs[batches]
            """)
            )
            assert rolled_back is not None
            await savepoint.rollback()
        assert (
            await db_session.execute(
                text("SELECT batches,batch_refs FROM ingestion_jobs")
            )
        ).one() == (0, [])
    assert await authorize_batch(db_session, lease) != rolled_back
