"""Verify admission before body consumption, with a real mounted ASGI path."""

from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from rag.api.dependencies import get_pipeline
from rag.config import Settings, settings


@pytest.mark.parametrize(
    "prefix,path", [("", "/documents"), ("/rag", "/rag/documents"), ("", "/documents/")]
)
async def test_reject_before_buffering_or_dependencies(app, monkeypatch, prefix, path):
    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")
    consumed = False

    async def stream():
        nonlocal consumed
        consumed = True
        yield b"private"

    factory = AsyncMock()

    async def get_spy_pipeline():
        return await factory()

    app.dependency_overrides[get_pipeline] = get_spy_pipeline
    transport = httpx.ASGITransport(app=app, root_path=prefix)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://private"
    ) as http:
        missing = await http.post(path, content=stream())
        assert missing.status_code == 401
        denied = await http.post(
            path,
            content=stream(),
            headers={
                "X-Authenticated-User": "alice",
                "Idempotency-Key": "existing",
                "X-Reviewed": "true",
                "Content-Type": "multipart/form-data; boundary=x",
            },
        )
    assert not consumed
    assert denied.status_code == 403
    assert denied.json() == {
        "code": "review_required",
        "request_id": denied.headers["x-request-id"],
    }
    factory.assert_not_called()


@pytest.mark.parametrize("mode", ["mixed", "reviewed", "unrestricted"])
def test_explicit_storage_mode_requires_bucket(mode):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ingestion_bucket="", ingestion_mode=mode)


async def test_pipeline_rejects_local_and_http_before_io(monkeypatch, tmp_path):
    from rag.ingest.pipeline import IngestPipeline, ReviewRequired

    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")
    repo, embedder = AsyncMock(), AsyncMock()
    pipeline = IngestPipeline(repo, embedder)
    with pytest.raises(ReviewRequired):
        await pipeline.ingest_file(str(tmp_path / "missing.md"), owner_id="alice")
    with pytest.raises(ReviewRequired):
        await pipeline.ingest_upload(b"text", source="x.md", owner_id="alice", key="k")
    assert not repo.mock_calls and not embedder.mock_calls


async def test_reviewed_startup_rejects_writable_login(monkeypatch, runtime_url):
    from rag.main import create_app

    monkeypatch.setattr(settings, "database_url", runtime_url)
    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")
    app = create_app()
    with pytest.raises(RuntimeError):
        async with app.router.lifespan_context(app):
            pass


@pytest.fixture
def mixed(directory, monkeypatch):
    monkeypatch.setattr(settings, "ingestion_mode", "mixed")
    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")


async def test_mixed_still_requires_model_permission(
    mixed, documents, monkeypatch, mock_model_permissions, caplog
):
    http, model = documents
    assert any(
        "Mixed ingestion enabled" in record.getMessage()
        for record in caplog.get_records("setup")
    )
    first = await http.post("/documents", files={"file": ("x.md", b"ok")})
    assert first.status_code == 201
    monkeypatch.setattr(settings, "model_egress_allowed", frozenset())
    rejected = await http.post(
        "/documents",
        headers={"Idempotency-Key": "new"},
        files={"file": ("x.md", b"new")},
    )
    assert rejected.status_code == 403
    assert rejected.json()["code"] == "model_egress_denied"
    model.embeddings.create.assert_awaited_once()


@pytest.mark.parametrize(
    "table,column", [("documents", "source"), ("chunks", "content")]
)
async def test_column_insert_alone_prevents_reviewed_startup(
    monkeypatch, db_session, reviewed_url, table, column
):
    from sqlalchemy import text
    from sqlalchemy.engine import make_url

    from rag.main import create_app

    role = make_url(reviewed_url).username
    monkeypatch.setattr(settings, "database_url", reviewed_url)
    monkeypatch.setattr(settings, "ingestion_mode", "reviewed")
    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")
    await db_session.execute(
        text(f"GRANT INSERT ({column}) ON public.{table} TO {role}")
    )
    await db_session.commit()
    try:
        app = create_app()
        with pytest.raises(RuntimeError, match="ingestion policy"):
            async with app.router.lifespan_context(app):
                pass
    finally:
        await db_session.execute(
            text(f"REVOKE INSERT ({column}) ON public.{table} FROM {role}")
        )
        await db_session.commit()


def test_default_and_pinned_policies():
    assert not Settings(
        _env_file=None, ingestion_bucket="", ingestion_mode="auto"
    ).reviewed_only
    for mode in ("auto", "reviewed"):
        assert Settings(
            _env_file=None, ingestion_bucket="approved-archive", ingestion_mode=mode
        ).reviewed_only
    assert not Settings(
        _env_file=None, ingestion_bucket="approved-archive", ingestion_mode="mixed"
    ).reviewed_only


def test_missing_bucket_never_prints_other_settings():
    with pytest.raises(ValidationError) as failure:
        Settings(
            _env_file=None,
            openai_api_key="private-sentinel",
            ingestion_mode="reviewed",
            ingestion_bucket="",
        )
    assert "private-sentinel" not in str(failure.value)
    assert "input_value" not in str(failure.value)
