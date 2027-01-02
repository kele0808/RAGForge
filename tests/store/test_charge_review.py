"""Only dedicated bucket reviewers can list potential charges."""

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from support.queue import seed

LIST = text("SELECT * FROM public.pending_ingestion_charges(:bucket,:after,:size)")


async def page(engine, bucket="sample", after=None, size=1):
    async with engine.begin() as conn:
        await conn.execute(text("SET TRANSACTION READ ONLY"))
        return (
            await conn.execute(LIST, {"bucket": bucket, "after": after, "size": size})
        ).all()


async def test_paginated_read_does_not_confirm_or_retry(db_session, billing_url):
    await seed(
        db_session,
        [
            ("sample", False, "cancelled", 0),
            ("sample", False, "cancelled", 3),
            ("sample", False, "uncertain", 1),
            ("sample", False, "running", 1),
            ("other", False, "uncertain", 2),
        ],
    )
    engine = create_async_engine(billing_url)
    params = {"login": make_url(billing_url).username}
    try:
        assert not await page(engine)
        await db_session.execute(
            text("""
            INSERT INTO charge_reviewers(bucket,login,login_oid)
            SELECT 'sample',rolname,oid FROM pg_catalog.pg_roles WHERE rolname=:login
        """),
            params,
        )
        await db_session.commit()
        assert not await page(engine, "other")
        (first,) = await page(engine)
        (second,) = await page(engine, after=first.job_id)
        assert first.job_id < second.job_id
        assert not await page(engine, after=second.job_id)
        assert set(first._mapping) == {
            "job_id",
            "state",
            "reserved_batches",
            "created_at",
        }
        assert {(r.state, r.reserved_batches) for r in (first, second)} == {
            ("cancelled", 3),
            ("uncertain", 1),
        }
        assert await page(engine, size=100) == [first, second]
        for bad_size in [0, 101, None]:
            with pytest.raises(DBAPIError, match="Invalid page size"):
                await page(engine, size=bad_size)
        async with engine.connect() as conn:
            with pytest.raises(DBAPIError):
                await conn.execute(text("SELECT * FROM ingestion_jobs"))
        # A second statement on the same physical connection must recheck access.
        async with engine.connect() as conn:
            lookup = {"bucket": "sample", "after": None, "size": 50}
            async with conn.begin():
                assert len((await conn.execute(LIST, lookup)).all()) == 2
                await db_session.execute(
                    text("DELETE FROM charge_reviewers WHERE login=:login"), params
                )
                await db_session.commit()
                assert not (await conn.execute(LIST, lookup)).all()
        await db_session.execute(
            text("""
            INSERT INTO charge_reviewers(bucket,login,login_oid)
            SELECT 'sample',rolname,oid FROM pg_catalog.pg_roles WHERE rolname=:login
        """),
            params,
        )
        await db_session.execute(
            text("UPDATE charge_reviewers SET login_oid=0 WHERE login=:login"), params
        )
        await db_session.commit()
        assert not await page(engine)
    finally:
        await db_session.execute(
            text("DELETE FROM charge_reviewers WHERE login=:login"), params
        )
        await db_session.commit()
        await engine.dispose()
    assert not await page_after_revocation(billing_url)


async def page_after_revocation(url):
    engine = create_async_engine(url)
    try:
        return await page(engine)
    finally:
        await engine.dispose()


async def test_other_logins_have_no_charge_listing_privilege(
    worker_url, monitor_url, reviewed_url
):
    for url in (worker_url, monitor_url, reviewed_url):
        with pytest.raises(DBAPIError, match="permission denied"):
            await page_after_revocation(url)


@pytest.mark.parametrize(
    "permission",
    [
        "EXECUTE ON FUNCTION public.pending_ingestion_charges(text,uuid,integer)",
        "INSERT(login) ON public.charge_reviewers",
        "EXECUTE ON FUNCTION public.ingestion_charge_batches(text,uuid)",
    ],
)
async def test_worker_cannot_also_administer_charge_review(
    worker_url, db_session, permission
):
    from rag.store.row_security import check_ingestion_role

    engine = create_async_engine(worker_url)
    role = make_url(worker_url).username
    # Only disposable fixture roles and fixed test privileges reach this DDL.
    try:
        await check_ingestion_role(engine, worker=True)
        await db_session.execute(text(f"GRANT {permission} TO {role}"))
        await db_session.commit()
        with pytest.raises(RuntimeError, match="ingestion role"):
            await check_ingestion_role(engine, worker=True)
    finally:
        await db_session.execute(text(f"REVOKE {permission} FROM {role}"))
        await db_session.commit()
        await engine.dispose()


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
async def test_charge_listing_rejects_pinned_snapshots(billing_url, isolation):
    engine = create_async_engine(billing_url, isolation_level=isolation)
    try:
        with pytest.raises(DBAPIError, match="READ COMMITTED"):
            await page(engine)
        async with engine.connect() as conn:
            with pytest.raises(DBAPIError, match="READ COMMITTED"):
                await conn.execute(
                    text(
                        "SELECT * FROM public.ingestion_charge_batches('sample',gen_random_uuid())"
                    )
                )
    finally:
        await engine.dispose()


async def test_batch_lookup_respects_state_scope_and_missing_history(
    db_session, billing_url
):
    await seed(
        db_session,
        [
            ("sample", False, "cancelled", 2),
            ("sample", False, "running", 0),
            ("other", False, "uncertain", 1),
        ],
    )
    ids = dict(
        (await db_session.execute(text("SELECT state,id FROM ingestion_jobs"))).all()
    )
    engine = create_async_engine(billing_url)
    login = make_url(billing_url).username

    async def lookup(state, bucket="sample"):
        async with engine.connect() as conn:
            return (
                await conn.execute(
                    text("SELECT * FROM public.ingestion_charge_batches(:bucket,:job)"),
                    {"bucket": bucket, "job": ids[state]},
                )
            ).all()

    try:
        assert not await lookup("cancelled")
        await db_session.execute(
            text("""
           INSERT INTO charge_reviewers SELECT 'sample',rolname,oid FROM pg_roles WHERE rolname=:login
        """),
            {"login": login},
        )
        await db_session.commit()
        assert await lookup("cancelled") == [(1, None), (2, None)]
        assert not await lookup("uncertain", "other")
        assert not await lookup("uncertain", "sample")
        assert not await lookup("running")
        await db_session.execute(
            text(
                "UPDATE ingestion_jobs SET lease_until=now()+interval '1 hour' WHERE state='running'"
            )
        )
        ref = await db_session.scalar(
            text(
                "UPDATE ingestion_jobs SET batches=1 WHERE state='running' RETURNING batch_refs[1]"
            )
        )
        await db_session.commit()
        assert not await lookup("running")
        await db_session.execute(
            text(
                "UPDATE ingestion_jobs SET state='uncertain',lease_until=NULL WHERE state='running'"
            )
        )
        await db_session.commit()
        assert await lookup("running") == [(1, ref.hex)]
    finally:
        await db_session.execute(
            text("DELETE FROM charge_reviewers WHERE login=:login"), {"login": login}
        )
        await db_session.commit()
        await engine.dispose()
    try:
        assert not await lookup("running")
    finally:
        await engine.dispose()
