"""Verify byte admission, provenance and rollback through real PostgreSQL."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import IPvAnyNetwork
from sqlalchemy import func, select

from rag.api.deps import get_client
from rag.config import settings
from rag.main import create_app
from rag.models.document import Document
from rag.retrieve.rerank import FakeReranker

pytestmark = pytest.mark.usefixtures("mock_model_permissions", "directory")


@pytest.fixture
async def documents(db_session, monkeypatch):
    monkeypatch.setattr(settings, "trusted_gateways", [IPvAnyNetwork("127.0.0.1")])
    monkeypatch.setattr(settings, "max_binary_upload_bytes", 5 * 1024 * 1024)
    monkeypatch.setattr(settings, "max_upload_bytes", 256 * 1024)
    monkeypatch.setattr(settings, "api_requests_per_minute", 60)
    app = create_app()
    model = AsyncMock()

    async def embeddings(model, input):
        return SimpleNamespace(
            data=[
                SimpleNamespace(index=i, embedding=[1.0] * settings.embedding_dim)
                for i in range(len(input))
            ]
        )

    model.embeddings.create.side_effect = embeddings
    app.dependency_overrides[get_client] = lambda: model
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Authenticated-User": "alice", "Idempotency-Key": "attempt1"},
        ) as client,
    ):
        app.state.reranker = FakeReranker()
        yield client, model


async def test_mixed_scan_rolls_back_and_pdf_retry_is_citable(
    documents, db_session, scanned_pdf, pdf_bytes, monkeypatch
):
    client, model = documents

    async def upload(raw):
        return await client.post(
            "/documents", files={"file": ("rules.PDF", raw, "application/pdf")}
        )

    failure = await upload(scanned_pdf)
    assert failure.status_code == 422 and failure.json()["code"] == "ocr_required"
    assert "Visible" not in failure.text
    assert await db_session.scalar(select(func.count()).select_from(Document)) == 0
    model.embeddings.create.assert_not_called()
    success = await upload(pdf_bytes)
    assert success.status_code == 201 and success.json()["chunk_count"] == 2
    monkeypatch.setattr(settings, "max_pdf_pages", 1)
    assert (await upload(pdf_bytes)).json() == success.json()
    assert model.embeddings.create.await_count == 1
    msg = SimpleNamespace(content='{"selections":[{"n":1,"unit":1}]}', refusal=None)
    model.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="stop", message=msg)]
    )
    answer = (await client.post("/chat", json={"question": "医院证明"})).json()
    (cite,) = answer["citations"]
    assert (cite["page"], cite["source"], cite["quote"]) == (
        2,
        "rules.PDF",
        "病假需要医院证明。",
    )
    assert cite["document_id"] == success.json()["document_id"]
    assert cite["char_range"] is None
    assert answer["text"] == "病假需要医院证明。[1]"


async def test_word_order_survives_retrieval(documents, docx_bytes):
    client, _ = documents
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    response = await client.post(
        "/documents", files={"file": ("policy.docx", docx_bytes, mime)}
    )
    assert response.status_code == 201
    result = await client.post("/retrieve", json={"query": "杭州"})
    (hit,) = result.json()["hits"]
    assert hit["page"] is None
    assert hit["content"] == "报销规则\n城市\t限额\n杭州\t300元\n附加说明"


async def test_file_limits_and_wrong_formats(documents, pdf_bytes, docx_bytes):
    client, model = documents
    for name, raw, status in [
        ("fake.pdf", docx_bytes, 422),
        ("fake.docx", pdf_bytes, 422),
        ("fake.md", pdf_bytes, 422),
        ("bad.xlsx", b"a", 400),
        ("oversize.md", b"a" * 262145, 413),
        ("oversize.pdf", b"x" * (5 * 1024 * 1024 + 1), 413),
    ]:
        r = await client.post("/documents", files={"file": (name, raw)})
        assert r.status_code == status
    model.embeddings.create.assert_not_called()


async def test_binary_upload_larger_than_markdown_budget(documents, docx_bytes):
    from io import BytesIO
    from zipfile import ZipFile

    client, _ = documents
    body = BytesIO(docx_bytes)
    with ZipFile(body, "a") as archive:
        archive.writestr("word/media/extra.bin", b"x" * 300000)
    r = await client.post("/documents", files={"file": ("a.docx", body.getvalue())})
    assert r.status_code == 201


async def test_corrupt_second_page_rejects_entire_document(documents, pdf_bytes):
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter

    client, model = documents
    writer = PdfWriter(clone_from=BytesIO(pdf_bytes))
    writer.pages[1].compress_content_streams()
    output = BytesIO()
    writer.write(output)
    raw = output.getvalue()
    # Corrupt only the compressed body. Leave all offsets and the first page intact.
    start = raw.index(b"stream\n", raw.index(b"/Filter /FlateDecode")) + len(
        b"stream\n"
    )
    end = raw.index(b"\nendstream", start)
    damaged = raw[:start] + b"x" * (end - start) + raw[end:]
    assert "Leave policy" in PdfReader(BytesIO(damaged)).pages[0].extract_text()
    r = await client.post("/documents", files={"file": ("damaged.pdf", damaged)})
    assert r.status_code == 422 and r.json()["code"] == "invalid_document"
    model.embeddings.create.assert_not_called()


async def test_chat_expands_ranked_child_and_rebinds_original_offsets(
    documents, db_session, monkeypatch
):
    import json
    from uuid import UUID

    from rag.store.repository import Repository

    client, model = documents
    rule = "甲" * 330 + "。"
    exception = "例外条件" + "乙" * 120 + "。"
    response = await client.post(
        "/documents", files={"file": ("scope.md", (rule + exception).encode())}
    )
    assert response.status_code == 201 and response.json()["chunk_count"] == 2
    rows = await Repository(db_session).get_chunks_by_document(
        UUID(response.json()["document_id"])
    )
    result = await client.post("/retrieve", json={"query": "例外条件", "top_k": 1})
    assert result.json()["hits"][0]["content"] == exception
    from rag.retrieve.service import RetrieveService
    from rag.types import ChunkHit

    # The returned child alone cannot satisfy the model's selection of the rule.
    seed = ChunkHit(**result.json()["hits"][0])
    monkeypatch.setattr(RetrieveService, "retrieve", AsyncMock(return_value=[seed]))
    msg = SimpleNamespace(content='{"selections":[{"n":1,"unit":1}]}', refusal=None)
    model.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="stop", message=msg)]
    )
    answer = (await client.post("/chat", json={"question": "例外条件"})).json()
    data = json.loads(
        model.chat.completions.create.await_args.kwargs["messages"][1]["content"]
    )
    assert [p["text"] for p in data["passages"]] == [rule, exception]
    (cite,) = answer["citations"]
    assert cite["chunk_id"] == str(rows[0].id)
    assert rows[0].content[slice(*cite["chunk_range"])] == rule == cite["quote"]
    # Simulate a previously retrieved seed after withdrawal. No generation is allowed.
    assert (await client.delete("/documents/" + seed.document_id)).status_code == 204
    after = await client.post("/chat", json={"question": "例外条件"})
    assert after.json()["status"] == "no_evidence"
    assert model.chat.completions.create.await_count == 1


async def test_comparison_requires_both_authorized_tickets(documents):
    import json

    client, model = documents

    async def upload(key, content, user="alice"):
        res = await client.post(
            "/documents",
            files={"file": ("case.md", content.encode())},
            headers={"Idempotency-Key": key, "X-Authenticated-User": user},
        )
        assert res.status_code == 201
        return res.json()["document_id"]

    a = await upload("ticket1", "工单ADX-156已完成。")
    await upload("ticket2", "工单ADX-157待审核。", "bob")
    await upload("distractor", "ADX-156 和 XYZ-157。")
    data = {"question": "对比 ADX-156 与 ADX-157"}
    create = model.chat.completions.create
    assert (await client.post("/chat", json=data)).json()["status"] == "no_evidence"
    create.assert_not_called()
    b = await upload("ticket3", "工单ADX-157待审核。")

    async def select(**kwargs):
        payload = json.loads(kwargs["messages"][1]["content"])
        assert payload["required_identifiers"] == ["ADX-156", "ADX-157"]
        choices = [
            {"n": p["n"], "unit": p["unit"]}
            for p in payload["passages"]
            if p["text"].startswith("工单")
        ]
        msg = SimpleNamespace(content=json.dumps({"selections": choices}), refusal=None)
        return SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="stop", message=msg)]
        )

    create.side_effect = select
    result = (await client.post("/chat", json=data)).json()
    assert {c["document_id"] for c in result["citations"]} == {a, b}
    assert (await client.delete("/documents/" + b)).status_code == 204
    assert (await client.post("/chat", json=data)).json()["status"] == "no_evidence"
    assert create.await_count == 1


async def test_egress_is_checked_per_operation_and_replay_is_local(
    documents, monkeypatch
):
    http, model = documents
    embed = model.embeddings.create
    chat = model.chat.completions.create
    monkeypatch.setattr(settings, "semantic_chunking", True)

    def allow(*purposes):
        monkeypatch.setattr(settings, "model_egress_allowed", frozenset(purposes))

    def denied(response):
        assert response.status_code == 403
        assert response.json() == {
            "code": "model_egress_denied",
            "request_id": response.headers["x-request-id"],
        }

    async def upload():
        return await http.post(
            "/documents", files={"file": ("private.md", b"private.\n\npolicy.")}
        )

    allow("query_embedding", "evaluation")
    denied(await upload())
    embed.assert_not_called()
    allow("document_embedding")
    first = await upload()
    assert first.status_code == 201
    embed.reset_mock()
    denied(await http.post("/retrieve", json={"query": "private"}))
    allow()
    assert (await upload()).json() == first.json()
    embed.assert_not_called()

    allow("query_embedding")
    question = {"question": "private"}
    history = [{"role": "user", "content": "sensitive"}]
    allow("query_embedding", "answer_generation")
    denied(await http.post("/chat", json=dict(question, history=history)))
    embed.assert_not_called()
    allow("query_embedding", "history_rewrite")
    denied(await http.post("/chat", json=question))
    embed.assert_awaited_once()
    chat.assert_not_called()
    allow()
    assert (await http.get("/ready")).status_code == 200
    assert (
        await http.delete("/documents/" + first.json()["document_id"])
    ).status_code == 204


async def test_unknown_principal_cannot_embed(documents):
    http, model = documents
    response = await http.post(
        "/retrieve",
        json={"query": "private"},
        headers={"X-Authenticated-User": "unknown"},
    )
    assert response.status_code == 403
    model.embeddings.create.assert_not_called()


async def test_quarantine_explicit_binding_and_deleted_replay(documents, db_session):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from rag.store.repository import NewChunk, Repository
    from rag.store.uploads import reserve_upload

    http, model = documents
    ids = []
    for key in ("attempt1", "removed"):
        async with db_session.begin():
            doc = await reserve_upload(
                db_session, owner_id="alice", key=key, source="a.md", raw=b"private"
            )
            await Repository(db_session).insert_document(
                doc, [NewChunk("private", 0, [1.0] * 1536)]
            )
            ids.append(doc.id)
    assert await Repository(db_session).soft_delete(ids[1], owner_id="alice")

    async def hits():
        return (await http.post("/retrieve", json={"query": "private"})).json()["hits"]

    assert await hits() == []
    assert (await http.delete(f"/documents/{ids[0]}")).status_code == 404
    bind = text(
        "SELECT bind_legacy_documents('alice', (SELECT id FROM principals WHERE subject='alice'), :ids)"
    )
    with pytest.raises(DBAPIError):
        await db_session.execute(bind, {"ids": ids[:1]})
    await db_session.rollback()
    await db_session.execute(bind, {"ids": ids})
    await db_session.commit()
    assert [h["document_id"] for h in await hits()] == [str(ids[0])]
    model.embeddings.create.reset_mock()
    files = {"file": ("a.md", b"private")}
    assert (await http.post("/documents", files=files)).json()["document_id"] == str(
        ids[0]
    )
    assert (
        await http.post(
            "/documents", files=files, headers={"Idempotency-Key": "removed"}
        )
    ).status_code == 409
    model.embeddings.create.assert_not_called()


async def test_revocation_during_upload_rolls_back(documents, db_session):
    from sqlalchemy import text

    http, model = documents
    embed = model.embeddings.create.side_effect

    async def revoke(**kwargs):
        await db_session.execute(
            text("UPDATE principals SET active=false WHERE subject='alice'")
        )
        await db_session.commit()
        return await embed(**kwargs)

    model.embeddings.create.side_effect = revoke
    response = await http.post("/documents", files={"file": ("a.md", b"private")})
    assert response.status_code == 403
    assert await db_session.scalar(select(func.count()).select_from(Document)) == 0


async def test_revoked_replay_never_reembeds(documents, db_session, monkeypatch):
    from sqlalchemy import text

    from rag.ingest.pipeline import IngestPipeline

    http, model = documents
    files = {"file": ("a.md", b"private")}
    assert (await http.post("/documents", files=files)).status_code == 201
    upload = IngestPipeline.ingest_upload

    async def revoke(self, *args, **kwargs):
        await db_session.execute(
            text("UPDATE principals SET active=false WHERE subject='alice'")
        )
        await db_session.commit()
        return await upload(self, *args, **kwargs)

    monkeypatch.setattr(IngestPipeline, "ingest_upload", revoke)
    assert (await http.post("/documents", files=files)).status_code == 403
    model.embeddings.create.assert_awaited_once()
