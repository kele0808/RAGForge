"""A task receipt never authorizes reading or changing another owner's work."""

from uuid import uuid4

import pytest

from rag.config import settings


@pytest.fixture(autouse=True)
def reviewed_deployment(directory, reviewed_url, monkeypatch):
    """Exercise the real startup check before the first HTTP request."""
    monkeypatch.setattr(settings, "database_url", reviewed_url)
    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")


async def test_jobs_disabled_without_storage(documents, monkeypatch):
    http, model = documents
    monkeypatch.setattr(settings, "ingestion_bucket", "")
    response = await http.post(
        "/ingestion-jobs", json={"registration_id": str(uuid4())}
    )
    assert response.status_code == 404
    model.embeddings.create.assert_not_called()


async def test_missing_job_is_opaque(documents, monkeypatch):
    http, _ = documents
    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")
    job = str(uuid4())
    assert (await http.get(f"/ingestion-jobs/{job}")).status_code == 404
    assert (await http.delete(f"/ingestion-jobs/{job}")).status_code == 404
    bad = await http.post(
        "/ingestion-jobs",
        json={"registration_id": job, "url": "https://example.invalid"},
    )
    assert bad.status_code == 422


async def test_task_status_and_cancellation_are_owner_only(
    documents, db_session, monkeypatch, directory, register_source
):
    from sqlalchemy import text

    http, _ = documents
    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")
    job = uuid4()
    await db_session.execute(
        text("""
      INSERT INTO ingestion_jobs(id,principal_id,registration_id,key_digest)
      VALUES (:job,:actor,:reg,repeat('a',64))
    """),
        {
            "job": job,
            "actor": directory["alice"],
            "reg": await register_source(directory["alice"]),
        },
    )
    await db_session.commit()
    path = f"/ingestion-jobs/{job}"
    for method in (http.get, http.delete):
        assert (
            await method(path, headers={"X-Authenticated-User": "bob"})
        ).status_code == 404
    assert (await http.get(path)).json() == {
        "job_id": str(job),
        "state": "queued",
        "document_id": None,
    }
    assert (await http.delete(path)).json()["state"] == "cancelled"
    assert (await http.delete(path)).json()["state"] == "cancelled"


async def test_registration_replay_and_cross_owner(
    documents, register_source, directory
):
    http, model = documents
    path = "/ingestion-jobs"
    body = {"registration_id": str(await register_source(directory["alice"]))}
    denied = await http.post(path, json=body, headers={"X-Authenticated-User": "bob"})
    assert denied.status_code == 404
    one = await http.post(path, json=body)
    assert one.status_code == 202
    assert (await http.post(path, json=body)).json() == one.json()
    assert (
        await http.post(path, json=body, headers={"Idempotency-Key": "another"})
    ).status_code == 409
    other = {"registration_id": str(await register_source(directory["alice"]))}
    assert (await http.post(path, json=other)).status_code == 422
    model.embeddings.create.assert_not_called()
    assert "private" not in one.text


@pytest.mark.parametrize(
    "scenario",
    [
        "success",
        "wrong_version",
        "tampered",
        "revoked",
        "cancelled",
        "timeout",
        "parser_change",
    ],
)
async def test_worker_publication(
    documents,
    register_source,
    directory,
    db_session,
    scenario,
    monkeypatch,
    mock_model_permissions,
    worker_engine,
):
    from io import BytesIO
    from unittest.mock import Mock

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from rag.ingest.job_worker import run_one

    http, model = documents
    registration = await register_source(directory["alice"])
    accepted = await http.post(
        "/ingestion-jobs", json={"registration_id": str(registration)}
    )
    path = "/ingestion-jobs/" + accepted.json()["job_id"]
    storage = Mock()
    body = b"tampered" if scenario == "tampered" else b"approved"
    storage.get_object.return_value = {
        "Body": BytesIO(body),
        "VersionId": "v2" if scenario == "wrong_version" else "v1",
        "ContentLength": len(body),
    }
    if scenario == "parser_change":
        from unittest.mock import AsyncMock

        from rag.ingest.formats import Section

        monkeypatch.setattr(
            "rag.ingest.job_worker.parse_upload",
            AsyncMock(return_value=[Section("different")]),
        )
    original = model.embeddings.create.side_effect

    async def generate(**kwargs):
        if scenario == "revoked":
            await db_session.execute(
                text("UPDATE ingestion_sources SET revoked_at=clock_timestamp()")
            )
            await db_session.commit()
        if scenario == "cancelled":
            assert (await http.delete(path)).status_code == 200
        if scenario == "timeout":
            raise TimeoutError
        return await original(**kwargs)

    model.embeddings.create.side_effect = generate
    sessions = async_sessionmaker(worker_engine, expire_on_commit=False)
    assert await run_one(sessions, storage, model)
    storage.get_object.assert_called_once_with(
        Bucket="approved-archive", Key="private/file.md", VersionId="v1"
    )
    receipt = (await http.get(path)).json()
    expected = {
        "success": "ready",
        "cancelled": "cancelled",
        "timeout": "uncertain",
        "revoked": "uncertain",
    }.get(scenario, "failed")
    assert receipt["state"] == expected
    assert await db_session.scalar(text("SELECT count(*) FROM documents")) == int(
        scenario == "success"
    )
    if scenario == "cancelled":
        from rag.store.queue_health import inspect_queue, needs_attention

        report = await inspect_queue(db_session.bind, settings.ingestion_bucket)
        assert needs_attention(report, 300)
        assert report["indexed"]["cancelled_with_reservations"] == 1
        assert report["indexed"]["cancelled_reserved_batches"] == 1
        assert report["indexed"]["uncertain"] == 0
        assert not await run_one(sessions, storage, model)
        model.embeddings.create.assert_awaited_once()
    if scenario in ("wrong_version", "tampered", "parser_change"):
        model.embeddings.create.assert_not_called()
    if scenario == "success":
        model.embeddings.create.side_effect = original
        response = await http.post("/retrieve", json={"query": "approved"})
        assert response.json()["hits"][0]["document_id"] == receipt["document_id"]
        assert (
            await http.delete("/documents/" + receipt["document_id"])
        ).status_code == 204
        assert (await http.get(path)).json()["state"] == "withdrawn"


@pytest.fixture
async def worker_engine(worker_url):
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(worker_url, pool_size=1, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()


async def test_separate_queue_privileges(worker_engine, reviewed_url):
    from sqlalchemy.ext.asyncio import create_async_engine

    from rag.store.row_security import check_ingestion_role

    api = create_async_engine(reviewed_url)
    try:
        await check_ingestion_role(api, worker=False)
        await check_ingestion_role(worker_engine, worker=True)
        with pytest.raises(RuntimeError):
            await check_ingestion_role(worker_engine, worker=False)
        with pytest.raises(RuntimeError):
            await check_ingestion_role(api, worker=True)
    finally:
        await api.dispose()


async def test_worker_cleanup_failure_has_no_private_context(
    documents,
    register_source,
    directory,
    worker_engine,
    mock_model_permissions,
    monkeypatch,
    caplog,
):
    from unittest.mock import AsyncMock, Mock

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from rag.ingest import job_worker

    http, model = documents
    reg = await register_source(directory["alice"])
    assert (
        await http.post("/ingestion-jobs", json={"registration_id": str(reg)})
    ).status_code == 202
    storage = Mock()
    from rag.ingest.formats import InvalidDocument

    storage.get_object.side_effect = InvalidDocument("private-object")
    monkeypatch.setattr(
        job_worker, "fail_job", AsyncMock(side_effect=RuntimeError("cleanup"))
    )
    with pytest.raises(RuntimeError, match="cleanup") as failure:
        await job_worker.run_one(async_sessionmaker(worker_engine), storage, model)
    assert failure.value.__context__ is None
    assert "private-object" not in caplog.text


async def test_noninherited_worker_membership_is_unsafe(reviewed_url, worker_url):
    import psycopg
    from psycopg import sql
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import create_async_engine

    from rag.store.row_security import check_ingestion_role

    worker = sql.Identifier(make_url(worker_url).username)
    api = sql.Identifier(make_url(reviewed_url).username)
    engine = create_async_engine(reviewed_url)
    with psycopg.connect(
        "postgresql://rag:rag@localhost:5432/ragforge_test", autocommit=True
    ) as admin:
        admin.execute(sql.SQL("GRANT {} TO {} WITH INHERIT FALSE").format(worker, api))
        try:
            with pytest.raises(RuntimeError):
                await check_ingestion_role(engine, worker=False)
        finally:
            admin.execute(sql.SQL("REVOKE {} FROM {}").format(worker, api))
            await engine.dispose()


async def test_storage_outage_preserves_unpaid_attempt(
    documents, register_source, directory, worker_engine, mock_model_permissions
):
    from unittest.mock import Mock

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from rag.ingest.job_worker import run_one
    from rag.ingest.object_source import StorageUnavailable

    http, model = documents
    reg = await register_source(directory["alice"])
    accepted = await http.post("/ingestion-jobs", json={"registration_id": str(reg)})
    storage = Mock()
    storage.get_object.side_effect = ConnectionError("storage outage")
    with pytest.raises(StorageUnavailable):
        await run_one(async_sessionmaker(worker_engine), storage, model)
    receipt = await http.get("/ingestion-jobs/" + accepted.json()["job_id"])
    assert receipt.json()["state"] == "running"
    model.embeddings.create.assert_not_called()


async def test_batch_traces_survive_later_timeout(
    documents,
    directory,
    db_session,
    register_source,
    worker_engine,
    mock_model_permissions,
    caplog,
    monkeypatch,
):
    from io import BytesIO
    from unittest.mock import Mock

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from rag.ingest.job_worker import run_one

    http, model = documents
    monkeypatch.setattr(settings, "semantic_chunking", False)
    caplog.set_level("INFO", logger="rag.providers.usage")
    content = "\n".join(f"# Private section {i}\nsecret" for i in range(65))
    reg = await register_source(directory["alice"], content)
    accepted = await http.post("/ingestion-jobs", json={"registration_id": str(reg)})
    path = "/ingestion-jobs/" + accepted.json()["job_id"]
    raw = content.encode()
    storage = Mock()
    storage.get_object.return_value = {
        "Body": BytesIO(raw),
        "ContentLength": len(raw),
        "VersionId": "v1",
    }
    original = model.embeddings.create.side_effect
    committed = []

    async def send(*, model, input):
        # A separate connection must see the reservation before the SDK call.
        refs = await db_session.scalar(text("SELECT batch_refs FROM ingestion_jobs"))
        await db_session.commit()
        committed.append([ref.hex for ref in refs])
        if len(committed) == 2:
            raise TimeoutError
        return await original(model=model, input=input)

    model.embeddings.create.side_effect = send
    assert await run_one(async_sessionmaker(worker_engine), storage, model)
    assert len(committed) == 2
    first, second = committed[1]
    assert first != second and committed[0] == [first]
    events = [r.getMessage() for r in caplog.records if r.name == "rag.providers.usage"]
    assert len(events) == 2
    assert f"request_id={first} " in events[0] and "result=returned" in events[0]
    assert f"request_id={second} " in events[1] and "result=timeout" in events[1]
    receipt = await http.get(path)
    assert receipt.json()["state"] == "uncertain"
    assert first not in receipt.text and second not in receipt.text
    for value in ("secret", "Private section", str(reg), accepted.json()["job_id"]):
        assert value not in "\n".join(events)
