from uuid import uuid4

import pytest

from rag.api.dependencies import get_pipeline
from rag.store.uploads import UploadConflict, UploadMismatch, UploadResult

KEY = {"Idempotency-Key": "key1"}


async def test_markdown_upload(client, app):
    pipeline = app.dependency_overrides[get_pipeline]()
    doc_id = uuid4()
    pipeline.ingest_upload.return_value = UploadResult(doc_id, 2)
    r = await client.post(
        "/documents", files={"file": ("rules.md", b"text")}, headers=KEY
    )
    assert r.status_code == 201
    assert r.json() == {"document_id": str(doc_id), "chunk_count": 2, "status": "ready"}
    pipeline.ingest_upload.assert_awaited_once_with(
        b"text", source="rules.md", owner_id="alice", key="key1"
    )


@pytest.mark.parametrize(
    ("name", "status"), [("bad.xlsx", 400), ("../a.md", 400), ("a\\b.md", 400)]
)
async def test_reject_paths_and_other_formats(client, name, status):
    r = await client.post("/documents", files={"file": (name, b"a")}, headers=KEY)
    assert r.status_code == status


async def test_reject_extra_fields_duplicate_files_and_missing_key(client, app):
    files = [("file", ("a.md", b"abc"))]
    assert (await client.post("/documents", files=files)).status_code == 422
    assert (
        await client.post("/documents", files=files * 2, headers=KEY)
    ).status_code == 422
    assert (
        await client.post(
            "/documents", files=files, data={"owner_id": "bob"}, headers=KEY
        )
    ).status_code == 422
    assert (
        await client.post("/documents", files=files, headers=list(KEY.items()) * 2)
    ).status_code == 422
    app.dependency_overrides[get_pipeline]().ingest_upload.assert_not_called()


@pytest.mark.parametrize(
    ("exc", "status"), [(UploadConflict, 409), (UploadMismatch, 422)]
)
async def test_replay_errors(client, app, exc, status):
    app.dependency_overrides[get_pipeline]().ingest_upload.side_effect = exc
    r = await client.post("/documents", files={"file": ("a.md", b"a")}, headers=KEY)
    assert r.status_code == status


async def test_oversize_request_with_or_without_content_length(client, app):
    async def stream():
        for _ in range(5):
            yield b"x" * 65536

    r = await client.post("/documents", headers=KEY, content=stream())
    assert r.status_code == 413
    r = await client.post(
        "/documents", files={"file": ("x.md", b"x" * 262145)}, headers=KEY
    )
    assert r.status_code == 413
    app.dependency_overrides[get_pipeline]().ingest_upload.assert_not_called()


async def test_incomplete_multipart_field_cannot_be_ignored(client, app):
    raw = (
        b'--abc\r\nContent-Disposition: form-data; name="file"; filename="a.md"\r\n\r\n'
        b'policy\r\n--abc\r\nContent-Disposition: form-data; name="owner_id"\r\n\r\nbob'
    )
    headers = KEY | {"Content-Type": "multipart/form-data; boundary=abc"}
    result = await client.post("/documents", headers=headers, content=raw)
    assert result.status_code in (400, 422)
    app.dependency_overrides[get_pipeline]().ingest_upload.assert_not_called()
