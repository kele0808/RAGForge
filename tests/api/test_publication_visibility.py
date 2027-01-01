"""Reviewed reads exclude historical uploads even if their names and text match."""

from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from rag.config import settings
from rag.ingest.job_worker import run_one
from rag.store.models import Document
from rag.store.repository import NewChunk, Repository
from rag.store.row_security import bind_transactions

pytestmark = pytest.mark.usefixtures("mock_model_permissions")


@pytest.fixture(autouse=True)
async def legacy_doc(directory, db_session, monkeypatch, reviewed_url):
    monkeypatch.setattr(settings, "database_url", reviewed_url)
    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")
    actor = directory["alice"]
    doc = Document(
        owner_id=f"principal/{actor}",
        principal_id=actor,
        source="file.md",
        status="ready",
    )
    await Repository(db_session).insert_document(
        doc, [NewChunk(content="approved", chunk_index=0, embedding=[1.0] * 1536)]
    )
    await db_session.commit()
    return doc.id


async def test_legacy_hidden_from_search_chat_and_sql(
    documents, legacy_doc, directory, reviewed_url
):
    http, model = documents
    search = await http.post("/retrieve", json={"query": "approved"})
    assert search.json() == {"hits": []}
    chat = await http.post("/chat", json={"question": "approved"})
    assert chat.json()["status"] == "no_evidence"
    model.chat.completions.create.assert_not_called()
    engine = create_async_engine(reviewed_url)
    try:
        async with async_sessionmaker(engine)() as session:
            bind_transactions(session, f"principal/{directory['alice']}")
            for table in ("documents", "chunks"):
                assert await session.scalar(text(f"SELECT count(*) FROM {table}")) == 0
    finally:
        await engine.dispose()
    assert (await http.delete(f"/documents/{legacy_doc}")).status_code == 204


async def test_approved_republication_does_not_bless_original(
    documents, legacy_doc, directory, register_source, worker_url, db_session
):
    http, model = documents
    reg = await register_source(directory["alice"])
    result = await http.post("/ingestion-jobs", json={"registration_id": str(reg)})
    assert result.status_code == 202
    storage = Mock()
    storage.get_object.return_value = {
        "Body": BytesIO(b"approved"),
        "ContentLength": 8,
        "VersionId": "v1",
    }
    engine = create_async_engine(worker_url)
    try:
        assert await run_one(async_sessionmaker(engine), storage, model)
    finally:
        await engine.dispose()
    receipt = (await http.get("/ingestion-jobs/" + result.json()["job_id"])).json()
    assert receipt["state"] == "ready"
    assert receipt["document_id"] != str(legacy_doc)
    hits = (await http.post("/retrieve", json={"query": "approved"})).json()["hits"]
    assert [h["document_id"] for h in hits] == [receipt["document_id"]]
    assert await db_session.scalar(text("SELECT count(*) FROM documents")) == 2


async def test_shared_legacy_has_no_implicit_approval(
    documents, legacy_doc, directory, db_session, monkeypatch
):
    GRANT = "SELECT public.grant_department_read(:dept,:doc,statement_timestamp(),statement_timestamp()+interval '1 hour','approved')"

    params = {
        "owner": directory["alice"],
        "reader": uuid4(),
        "dept": uuid4(),
        "doc": legacy_doc,
    }
    for statement in (
        "INSERT INTO principals SELECT :reader,tenant_id,'reviewreader',true FROM principals WHERE id=:owner",
        "INSERT INTO departments SELECT :dept, tenant_id FROM principals WHERE id=:owner",
        "INSERT INTO department_members SELECT :dept,tenant_id,:reader FROM principals WHERE id=:owner",
        "INSERT INTO department_managers SELECT :dept,tenant_id,:owner,session_user,(SELECT oid FROM pg_roles WHERE rolname=session_user) FROM principals WHERE id=:owner",
        GRANT,
    ):
        await db_session.execute(text(statement), params)
    await db_session.commit()
    monkeypatch.setattr(settings, "department_sharing_enabled", True)
    http, _ = documents
    response = await http.post(
        "/retrieve",
        headers={"X-Authenticated-User": "reviewreader"},
        json={"query": "approved"},
    )
    assert response.headers["x-retrieval-scope"] == "private-and-department"
    assert response.json() == {"hits": []}


async def test_application_predicate_filters_before_rls(
    db_session, directory, monkeypatch
):
    from sqlalchemy import select

    from rag.retrieve.acl import visible_clause

    actor = f"principal/{directory['alice']}"
    # This fixture is table owner, so row security cannot mask a missing predicate.
    assert (
        await db_session.scalar(
            select(Document.id).where(visible_clause(actor, db_session))
        )
        is None
    )
    monkeypatch.setattr(settings, "ingestion_mode", "mixed")
    assert (
        await db_session.scalar(
            select(Document.id).where(visible_clause(actor, db_session))
        )
        is not None
    )


async def test_publication_requires_binding_at_commit(db_session, legacy_doc):
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        async with db_session.begin():
            await db_session.execute(
                text(
                    "UPDATE public.documents SET publication_job_id=:job WHERE id=:doc"
                ),
                {"job": uuid4(), "doc": legacy_doc},
            )
    assert (
        await db_session.scalar(text("SELECT publication_job_id FROM documents"))
        is None
    )


async def test_migration_recovers_only_matching_receipts(
    db_session, legacy_doc, register_source, directory
):
    """Rehearse an upgrade from 0015 on the disposable database inside one rollback."""
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory

    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[2] / "alembic"))
    migration = scripts.get_revision("0016").module
    # Unwind later revisions before dropping columns used by their triggers.
    newer = [r.module for r in scripts.iterate_revisions("head", "0016")]

    def apply(session, step):
        with Operations.context(MigrationContext.configure(session.connection())):
            step()

    actor = directory["alice"]
    approved, wrong, pending = uuid4(), uuid4(), uuid4()
    for index, (doc, owner, batches) in enumerate(
        ((approved, actor, 1), (wrong, directory["bob"], 1), (pending, actor, 0))
    ):
        reg = await register_source(actor)
        await db_session.execute(
            text("""
            INSERT INTO documents(id,owner_id,principal_id,source,status)
            VALUES (:doc,:owner,:actor,'file.md','ready')
        """),
            {"doc": doc, "owner": f"principal/{owner}", "actor": owner},
        )
        await db_session.execute(
            text("""
            INSERT INTO ingestion_jobs(principal_id,registration_id,key_digest,document_id,state,attempt,batches)
            VALUES (:actor,:reg,:digest,:doc,'ready',1,:batches)
        """),
            {
                "actor": actor,
                "reg": reg,
                "digest": str(index) * 64,
                "doc": doc,
                "batches": batches,
            },
        )
    await db_session.commit()
    try:
        for revision in newer:
            await db_session.run_sync(apply, revision.downgrade)
        await db_session.run_sync(apply, migration.downgrade)
        await db_session.run_sync(apply, migration.upgrade)
        for revision in reversed(newer):
            await db_session.run_sync(apply, revision.upgrade)
        rows = (
            await db_session.scalars(
                text("SELECT id FROM documents WHERE publication_job_id IS NOT NULL")
            )
        ).all()
        assert rows == [approved]
        assert legacy_doc not in rows
    finally:
        await db_session.rollback()


async def test_owner_mismatch_and_receipt_reuse_are_rejected(
    db_session, directory, legacy_doc, register_source
):
    from sqlalchemy.exc import IntegrityError

    actor = directory["alice"]
    reg = await register_source(actor)
    job = uuid4()
    await db_session.execute(
        text("""
        INSERT INTO ingestion_jobs(id,principal_id,registration_id,key_digest,document_id,state,attempt,batches)
        VALUES (:job,:actor,:reg,repeat('a',64),:doc,'ready',1,1)
    """),
        {"job": job, "actor": actor, "reg": reg, "doc": legacy_doc},
    )
    await db_session.commit()
    for doc, owner in [(legacy_doc, directory["bob"]), (uuid4(), actor)]:
        with pytest.raises(IntegrityError) as failure:
            async with db_session.begin():
                if doc == legacy_doc:
                    await db_session.execute(
                        text("""
                        UPDATE documents SET principal_id=:owner,publication_job_id=:job WHERE id=:doc
                    """),
                        {"job": job, "owner": owner, "doc": doc},
                    )
                else:
                    db_session.add(
                        Document(
                            id=doc,
                            owner_id=f"principal/{owner}",
                            principal_id=owner,
                            source="file.md",
                            status="ready",
                            publication_job_id=job,
                        )
                    )
        assert "fk_document_publication" in str(failure.value)
