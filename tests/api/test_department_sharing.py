"""Real SQL privileges, request scope and in-flight changes with offline inference."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from rag.config import settings

pytestmark = pytest.mark.usefixtures("mock_model_permissions", "directory")
READER = {"X-Authenticated-User": "reader"}
GRANT = """SELECT public.grant_department_read(:dept, :doc, statement_timestamp(),
            statement_timestamp() + interval '1 hour', 'approved')"""


@pytest.fixture
async def share(documents, db_session, directory):
    http, _ = documents
    response = await http.post(
        "/documents", files={"file": ("rule.md", b"private policy.")}
    )
    params = {
        "doc": UUID(response.json()["document_id"]),
        "dept": uuid4(),
        "owner": directory["alice"],
        "reader": uuid4(),
        "outsider": directory["bob"],
    }
    for statement in (
        "INSERT INTO principals SELECT :reader, tenant_id, 'reader', true FROM principals WHERE id=:owner",
        "INSERT INTO departments SELECT :dept, tenant_id FROM principals WHERE id=:owner",
        "INSERT INTO department_members SELECT :dept, tenant_id, :reader FROM principals WHERE id=:owner",
        "INSERT INTO department_managers SELECT :dept, tenant_id, :owner, session_user, (SELECT oid FROM pg_catalog.pg_roles WHERE rolname=session_user) FROM principals WHERE id=:owner",
    ):
        await db_session.execute(text(statement), params)
    params["grant_id"] = await db_session.scalar(text(GRANT), params)
    await db_session.commit()
    return params


async def search(http):
    return await http.post("/retrieve", headers=READER, json={"query": "policy"})


async def test_read_only_and_private_history(share, documents, monkeypatch):
    http, model = documents
    assert (await search(http)).json()["hits"] == []
    monkeypatch.setattr(settings, "department_sharing_enabled", True)
    result = await search(http)
    assert result.headers["x-retrieval-scope"] == "private-and-department"
    assert [hit["document_id"] for hit in result.json()["hits"]] == [str(share["doc"])]
    assert (
        await http.delete(f"/documents/{share['doc']}", headers=READER)
    ).status_code == 404
    data = {"question": "policy", "history": [{"role": "user", "content": "policy"}]}
    model.chat.completions.create.return_value = completion('{"user_turn":0}')
    answer = await http.post("/chat", headers=READER, json=data)
    assert answer.headers["x-retrieval-scope"] == "private"
    assert answer.json()["status"] == "no_evidence"
    model.chat.completions.create.assert_awaited_once()
    replay = await http.post(
        "/documents", headers=READER, files={"file": ("rule.md", b"private policy.")}
    )
    assert replay.status_code == 201 and replay.json()["document_id"] != str(
        share["doc"]
    )


def completion(content):
    message = SimpleNamespace(content=content, refusal=None)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")]
    )


async def test_revoke_during_generation(share, documents, db_session, monkeypatch):
    http, model = documents
    monkeypatch.setattr(settings, "department_sharing_enabled", True)

    async def revoke(**kwargs):
        assert "private policy" in kwargs["messages"][1]["content"]
        await db_session.execute(
            text("SELECT public.revoke_department_read(:grant_id,'withdrawn')"), share
        )
        await db_session.commit()
        return completion('{"selections":[{"n":1,"unit":1}]}')

    model.chat.completions.create.side_effect = revoke
    response = await http.post("/chat", headers=READER, json={"question": "policy"})
    model.chat.completions.create.assert_awaited_once()
    assert response.json()["status"] == "no_evidence"
    assert "private policy" not in response.text
    assert (await search(http)).json()["hits"] == []


async def test_cross_tenant_and_unscoped_manager_denied(share, db_session):
    with pytest.raises(DBAPIError, match="foreign key"):
        await db_session.execute(
            text(
                "INSERT INTO department_members SELECT :dept,tenant_id,:outsider FROM principals WHERE id=:owner"
            ),
            share,
        )
    await db_session.rollback()
    await db_session.execute(text("DELETE FROM department_managers"))
    with pytest.raises(DBAPIError, match="denied"):
        await db_session.execute(text(GRANT), share)


async def test_retry_does_not_create_second_live_grant(share, db_session):
    # A second grant could survive revocation of the first one after a lost response.
    with pytest.raises(DBAPIError, match="uq_department_open_grant"):
        await db_session.execute(text(GRANT), share)


@pytest.mark.parametrize(
    "withdraw",
    [
        "DELETE FROM department_members WHERE principal_id=:reader",
        "UPDATE principals SET active=false WHERE id=:owner",
        "UPDATE documents SET deleted_at=now() WHERE id=:doc",
        "UPDATE department_grants SET starts_at=now()-interval '1 day',ends_at=now() WHERE id=:grant_id",
        "UPDATE department_grants SET starts_at=now()+interval '1 minute' WHERE id=:grant_id",
    ],
)
async def test_read_requires_current_authority(
    share, documents, db_session, monkeypatch, withdraw
):
    http, _ = documents
    monkeypatch.setattr(settings, "department_sharing_enabled", True)
    assert (await search(http)).json()["hits"]
    await db_session.execute(text(withdraw), share)
    await db_session.commit()
    assert (await search(http)).json()["hits"] == []


async def test_database_scope_without_application_predicates(
    share, runtime_url, monkeypatch
):
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from rag.retrieve.acl import bind_read_scope
    from rag.store.row_security import bind_transactions

    monkeypatch.setattr(settings, "department_sharing_enabled", True)
    actor = f"principal/{share['reader']}"
    engine = create_async_engine(runtime_url, pool_size=1, max_overflow=0)
    try:
        for history in (False, True):
            async with AsyncSession(engine) as session:
                bind_transactions(session, actor)
                bind_read_scope(session, actor, has_history=history)
                for table in ("documents", "chunks"):
                    assert await session.scalar(
                        text(f"SELECT count(*) FROM {table}")
                    ) == int(not history)
                # Read access must never authorize mutation through the definer.
                assert not await session.scalar(
                    text("SELECT public.withdraw_document(:doc)"), share
                )
                await session.commit()
                assert await session.scalar(text("SELECT count(*) FROM chunks")) == int(
                    not history
                )
    finally:
        await engine.dispose()


async def test_online_scan_diagnostics(share, documents, monkeypatch, caplog):
    import asyncio
    import logging

    monkeypatch.setattr(settings, "vector_scan_timeout_ms", 3000)
    monkeypatch.setattr(settings, "vector_exact_limit", 256)
    monkeypatch.setattr(settings, "department_sharing_enabled", True)
    http, _ = documents
    with caplog.at_level(logging.INFO, logger="rag.api.boundary"):
        search_result, chat = await asyncio.gather(
            search(http),
            http.post(
                "/chat",
                headers={"X-Authenticated-User": "bob"},
                json={"question": "sensitive-phrase"},
            ),
        )
    assert search_result.status_code == chat.status_code == 200
    for result, status in ((search_result, "hits"), (chat, "no_evidence")):
        lines = [
            r.getMessage()
            for r in caplog.records
            if result.headers["x-request-id"] in r.getMessage()
        ]
        assert len(lines) == 1
        line = lines[0]
        assert f"outcome={status}" in line
        assert ("scan=exact" if status == "hits" else "scan=adaptive_empty") in line
        assert "short_routes=1" in line
        assert "rerank=skipped" in line and "retrieval_ms=" in line
        for private in (
            "sensitive-phrase",
            "private policy",
            "reader",
            "bob",
            str(share["doc"]),
        ):
            assert private not in line
