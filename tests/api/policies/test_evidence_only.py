"""Run the real job and role boundaries with an in-memory object version."""

from datetime import date
from io import BytesIO
from unittest.mock import Mock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from support.policies import issue, query, term

from rag.config import settings
from rag.ingest.job_worker import run_one
from rag.retrieve.policy import lookup_policy
from rag.store.jobs import LeaseLost, authorize_batch, claim_job
from rag.store.row_security import bind_transactions


@pytest.fixture
async def worker(worker_url):
    engine = create_async_engine(worker_url, pool_size=1)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def test_restricted_publication_and_current_access(
    governance,
    documents,
    db_session,
    worker,
    directory,
    register_source,
    monkeypatch,
    mock_model_permissions,
    reviewed_url,
):
    http, model = documents
    monkeypatch.setattr(settings, "semantic_chunking", True)
    actor = directory["alice"]
    content = "AX-01 禁运。\nAX-02 可以配送。"
    registration = await register_source(actor, content, evidence_only=True)
    body = {"registration_id": str(registration)}
    assert (
        await http.post("/ingestion-jobs", json=body | {"evidence_only": False})
    ).status_code == 422
    accepted = await http.post("/ingestion-jobs", json=body)
    assert accepted.status_code == 202
    async with worker() as session:
        assert not await session.scalar(
            text("""
           SELECT true FROM public.reviewed_source(:reg,:actor,'approved-archive')
        """),
            {"reg": registration, "actor": actor},
        )
    raw = content.encode()
    storage = Mock()
    storage.get_object.return_value = {
        "Body": BytesIO(raw),
        "ContentLength": len(raw),
        "VersionId": "v1",
    }
    assert await run_one(worker, storage, model)
    model.embeddings.create.assert_not_called()
    receipt = (await http.get("/ingestion-jobs/" + accepted.json()["job_id"])).json()
    assert receipt["state"] == "ready"
    row = (
        await db_session.execute(
            text("""
        SELECT j.batches,s.review_digest,c.id,c.chunk_index,c.page,
          encode(sha256(convert_to(c.content,'UTF8')),'hex') AS digest,
          c.embedding IS NULL AND c.tsv IS NULL AS unindexed
        FROM ingestion_jobs j JOIN ingestion_sources s ON s.id=j.registration_id
        JOIN chunks c ON c.document_id=j.document_id WHERE s.id=:reg
    """),
            {"reg": registration},
        )
    ).one()
    assert row.batches == 0 and row.unindexed
    await db_session.commit()
    doc = {
        "document_id": receipt["document_id"],
        "review_digest": row.review_digest,
        "evidence": [
            {
                "id": str(row.id),
                "page": row.page,
                "chunk_index": row.chunk_index,
                "digest": row.digest,
            }
        ],
    }
    await issue(db_session, governance, 0, [term(doc)])
    for route, extra in (("lookup", {}), ("replay", {"batch": 1})):
        answer = await http.post("/policies/" + route, json=query(governance) | extra)
        assert answer.json()["evidence"][0]["quote"] == content
    model.embeddings.create.assert_not_called()
    assert (await http.post("/retrieve", json={"query": "AX-01"})).json()["hits"] == []
    assert (await http.post("/chat", json={"question": "AX-01"})).json()[
        "status"
    ] == "no_evidence"
    model.chat.completions.create.assert_not_called()
    engine = create_async_engine(reviewed_url)
    try:
        # Pin the physical connection across commits to detect leaked lookup flags.
        async with engine.connect() as conn, AsyncSession(bind=conn) as session:
            owner = f"principal/{actor}"
            bind_transactions(session, owner)
            for batch in (None, 1):
                assert await lookup_policy(
                    session,
                    owner=owner,
                    scope_id=governance,
                    business_date=date(2026, 7, 18),
                    batch=batch,
                )
                async with session.begin():
                    assert (
                        await session.scalar(text("SELECT public.rag_actor()")) == actor
                    )
                    assert not await session.scalar(text("SELECT count(*) FROM chunks"))
    finally:
        await engine.dispose()
    assert (
        await http.delete("/documents/" + receipt["document_id"])
    ).status_code == 204
    assert (
        await http.post("/policies/lookup", json=query(governance))
    ).status_code == 404


async def test_model_free_worker_leaves_normal_queue_untouched(
    documents, worker, directory, register_source, db_session, monkeypatch
):
    http, _ = documents
    monkeypatch.setattr(settings, "model_egress_allowed", frozenset())
    for restricted in [False, True]:
        reg = await register_source(directory["alice"], evidence_only=restricted)
        assert (
            await http.post(
                "/ingestion-jobs",
                json={"registration_id": str(reg)},
                headers={"Idempotency-Key": str(reg)},
            )
        ).status_code == 202
    storage = Mock()
    storage.get_object.return_value = {
        "Body": BytesIO(b"approved"),
        "ContentLength": 8,
        "VersionId": "v1",
    }
    assert await run_one(worker, storage, None)
    assert not await run_one(worker, storage, None)
    assert (
        await db_session.execute(
            text("SELECT state,attempt FROM ingestion_jobs ORDER BY attempt")
        )
    ).all() == [("queued", 0), ("ready", 1)]


async def test_no_dispatch_or_reclassification(
    documents, db_session, directory, register_source
):
    http, _ = documents
    reg = await register_source(directory["alice"], evidence_only=True)
    await http.post("/ingestion-jobs", json={"registration_id": str(reg)})
    lease = await claim_job(db_session)
    with pytest.raises(LeaseLost):
        await authorize_batch(db_session, lease)
    with pytest.raises(DBAPIError, match="Immutable approval"):
        await db_session.execute(
            text("UPDATE ingestion_sources SET evidence_only=false")
        )


async def test_mismatched_publication_rolls_back_receipt_and_document(
    documents, directory, db_session, register_source
):
    from uuid import UUID, uuid4

    http, _ = documents
    actor = directory["alice"]
    reg = await register_source(actor, evidence_only=True)
    response = await http.post("/ingestion-jobs", json={"registration_id": str(reg)})
    params = {
        "job": UUID(response.json()["job_id"]),
        "doc": uuid4(),
        "owner": f"principal/{actor}",
        "actor": actor,
    }
    # Simulate a faulty worker that drops the restriction but keeps a valid FK.
    with pytest.raises(DBAPIError, match="Publication purpose mismatch"):
        async with db_session.begin():
            await db_session.execute(
                text("""
                INSERT INTO documents(id,owner_id,principal_id,publication_job_id,status,source)
                VALUES (:doc,:owner,:actor,:job,'ready','file.md')
            """),
                params,
            )
            await db_session.execute(
                text("""
                UPDATE ingestion_jobs SET state='ready',document_id=:doc WHERE id=:job
            """),
                params,
            )
    assert not await db_session.scalar(text("SELECT count(*) FROM documents"))
    assert await db_session.scalar(text("SELECT state FROM ingestion_jobs")) == "queued"


async def test_restricted_registration_prevents_schema_rollback(
    db_session, directory, register_source
):
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory

    migration = (
        ScriptDirectory(str(Path(__file__).resolve().parents[3] / "alembic"))
        .get_revision("0018")
        .module
    )

    def downgrade(session):
        with Operations.context(MigrationContext.configure(session.connection())):
            migration.downgrade()

    await register_source(directory["alice"], evidence_only=True)
    with pytest.raises(DBAPIError, match="Archive restricted registrations"):
        async with db_session.begin():
            await db_session.run_sync(downgrade)
    assert await db_session.scalar(text("SELECT evidence_only FROM ingestion_sources"))


async def test_evidence_only_has_no_batch_references(
    documents, directory, register_source, worker, db_session
):
    http, _ = documents
    reg = await register_source(directory["alice"], evidence_only=True)
    assert (
        await http.post("/ingestion-jobs", json={"registration_id": str(reg)})
    ).status_code == 202
    storage = Mock()
    storage.get_object.return_value = {
        "Body": BytesIO(b"approved"),
        "ContentLength": 8,
        "VersionId": "v1",
    }
    assert await run_one(worker, storage, None)
    assert (
        await db_session.execute(
            text("SELECT state,batches,batch_refs FROM ingestion_jobs")
        )
    ).one() == ("ready", 0, [])
