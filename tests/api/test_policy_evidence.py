"""Real RLS, signed schedules and date boundaries. No external models."""

import json
from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from rag.config import settings
from rag.store.jobs import authorize_batch, claim_job, publish
from rag.store.repository import NewChunk

LOOKUP = "/policies/lookup"
REPLAY = "/policies/replay"
ISSUE = text(
    "SELECT public.issue_policy(:scope,:baseline,:key,CAST(:entries AS jsonb),:reason)"
)


@pytest.fixture(autouse=True)
async def governance(directory, reviewed_url, monkeypatch, db_session):
    monkeypatch.setattr(settings, "database_url", reviewed_url)
    monkeypatch.setattr(settings, "ingestion_bucket", "approved-archive")
    monkeypatch.setattr(settings, "policy_lookup_enabled", True)
    scope = uuid4()
    params = {"id": scope, "actor": directory["alice"]}
    for sql in (
        "INSERT INTO policy_scopes(id,tenant_id,scope_key) SELECT :id,tenant_id,'lodging.standard.shanghai' FROM principals WHERE id=:actor",
        "INSERT INTO policy_publishers SELECT :id,session_user,oid FROM pg_roles WHERE rolname=session_user",
        "INSERT INTO policy_auditors SELECT :id,tenant_id,id FROM principals WHERE id=:actor",
    ):
        await db_session.execute(text(sql), params)
    await db_session.commit()
    return scope


@pytest.fixture
async def evidence(db_session, register_source, directory):
    async def make(value, owner="alice"):
        actor = directory[owner]
        parts = (f"每晚限额{value}元。", "仅适用于标准房。")
        reg = await register_source(actor, "".join(parts))
        await db_session.execute(
            text("""
          INSERT INTO ingestion_jobs(principal_id,registration_id,key_digest)
          VALUES (:actor,:reg,:digest)
        """),
            {"actor": actor, "reg": reg, "digest": sha256(reg.bytes).hexdigest()},
        )
        await db_session.commit()
        lease = await claim_job(db_session)
        await authorize_batch(db_session, lease)
        await publish(
            db_session,
            lease,
            "file.md",
            [
                NewChunk(content=content, chunk_index=i, embedding=[1.0] * 1536)
                for i, content in enumerate(parts)
            ],
        )
        row = (
            await db_session.execute(
                text("""
          SELECT j.document_id,s.review_digest,
            jsonb_agg(jsonb_build_object('id',c.id,'page',c.page,'chunk_index',c.chunk_index,'digest',encode(sha256(convert_to(c.content,'UTF8')),'hex'))
            ORDER BY c.chunk_index) AS evidence
          FROM ingestion_jobs j JOIN ingestion_sources s ON s.id=j.registration_id
          JOIN chunks c ON c.document_id=j.document_id
          WHERE j.id=:job GROUP BY j.document_id,s.review_digest
        """),
                {"job": lease.id},
            )
        ).one()
        await db_session.commit()
        return {
            "document_id": str(row.document_id),
            "review_digest": row.review_digest,
            "evidence": row.evidence,
        }

    return make


def term(doc, start="2026-01-01", end=None):
    return dict(doc, start=start, end=end)


async def issue(session, scope, baseline, entries, key=None):
    async with session.begin():
        return await session.scalar(
            ISSUE,
            {
                "scope": scope,
                "baseline": baseline,
                "entries": json.dumps(entries),
                "key": key or uuid4(),
                "reason": "Approved schedule",
            },
        )


def query(scope, day="2026-07-18"):
    return {"scope_id": str(scope), "business_date": day}


async def test_retroactive_correction_and_replay(
    governance, documents, db_session, evidence
):
    http, model = documents
    scope = governance
    old = await evidence(550)
    correction = await evidence(600)
    assert await issue(db_session, scope, 0, [term(old)]) == 1
    assert (
        await issue(
            db_session,
            scope,
            1,
            [
                term(old, end="2026-07-01"),
                term(correction, "2026-07-01", "2026-08-01"),
                term(old, "2026-08-01"),
            ],
        )
        == 2
    )
    for day, value in (
        ("2026-06-30", 550),
        ("2026-07-01", 600),
        ("2026-07-31", 600),
        ("2026-08-01", 550),
    ):
        result = await http.post(LOOKUP, json=query(scope, day))
        assert result.status_code == 200
        assert result.json()["batch"] == 2
        assert [q["quote"] for q in result.json()["evidence"]] == [
            f"每晚限额{value}元。",
            "仅适用于标准房。",
        ]
    replay = await http.post(REPLAY, json=query(scope) | {"batch": 1})
    assert replay.json()["evidence"][0]["quote"] == "每晚限额550元。"
    assert (
        await http.post(LOOKUP, json=query(scope) | {"batch": 1})
    ).status_code == 422
    assert (await http.post(LOOKUP, json={"scope_id": str(scope)})).status_code == 422
    assert (
        await http.post(
            LOOKUP, json=query(scope), headers={"X-Authenticated-User": "bob"}
        )
    ).status_code == 404
    await db_session.execute(text("DELETE FROM policy_auditors"))
    await db_session.commit()
    assert (
        await http.post(REPLAY, json=query(scope) | {"batch": 1})
    ).status_code == 404
    assert (
        await http.delete("/documents/" + correction["document_id"])
    ).status_code == 204
    assert (await http.post(LOOKUP, json=query(scope))).status_code == 404
    model.embeddings.create.assert_not_called()
    model.chat.completions.create.assert_not_called()


async def test_atomic_schedule_and_exact_replay(governance, db_session, evidence):
    a, b = await evidence(500), await evidence(600, "bob")
    key = uuid4()
    assert await issue(db_session, governance, 0, [term(a)], key) == 1
    assert await issue(db_session, governance, 0, [term(a)], key) == 1
    for baseline, entries, request in (
        (0, [term(a)], None),
        (1, [], key),
        (1, [term(b)], None),
        (1, [term(a), term(a)], None),
        (1, [term(a, end="2026-02-01"), term(a, "2026-03-01")], None),
        (1, [term(a) | {"review_digest": "0" * 64}], None),
        (1, [term(a) | {"evidence": []}], None),
        (1, [term(a) | {"evidence": a["evidence"] * 2}], None),
        (1, [term(a) | {"evidence": b["evidence"]}], None),
    ):
        with pytest.raises(DBAPIError):
            await issue(db_session, governance, baseline, entries, request)
    await db_session.execute(text("DELETE FROM policy_publishers"))
    await db_session.commit()
    with pytest.raises(DBAPIError):
        await issue(db_session, governance, 1, [])


@pytest.mark.parametrize("change", ["content='changed'", "page=8", "chunk_index=9"])
async def test_no_partial_answer_after_change(
    change, governance, documents, db_session, evidence
):
    http, _ = documents
    doc = await evidence(500)
    await issue(db_session, governance, 0, [term(doc)])
    await db_session.execute(text(f"UPDATE chunks SET {change} WHERE chunk_index=1"))
    await db_session.commit()
    result = await http.post(LOOKUP, json=query(governance))
    assert result.status_code == 404 and "每晚限额" not in result.text


async def test_stop_freeze_and_absent_ranges(
    governance, documents, db_session, evidence
):
    http, _ = documents
    a = await evidence(600)
    await issue(db_session, governance, 0, [term(a, "2026-07-01", "2026-08-01")])
    for date in ("2026-06-30", "2026-08-01"):
        assert (
            await http.post(LOOKUP, json=query(governance, date))
        ).status_code == 404
    await issue(db_session, governance, 1, [])
    assert (await http.post(LOOKUP, json=query(governance))).status_code == 404
    replay = query(governance) | {"batch": 1}
    assert (await http.post(REPLAY, json=replay)).status_code == 200
    await db_session.execute(text("UPDATE policy_scopes SET frozen=true"))
    await db_session.commit()
    assert (await http.post(REPLAY, json=replay)).status_code == 404
    with pytest.raises(DBAPIError):
        await issue(db_session, governance, 2, [term(a)])


async def test_independent_publishers_cannot_overwrite_same_baseline(
    governance, db_session, evidence
):
    import asyncio

    from sqlalchemy.ext.asyncio import AsyncSession

    a, b = await evidence(500), await evidence(550)

    async def submit(doc):
        async with AsyncSession(db_session.bind) as session:
            return await issue(session, governance, 0, [term(doc)])

    outcomes = await asyncio.gather(submit(a), submit(b), return_exceptions=True)
    assert outcomes.count(1) == 1
    assert sum(isinstance(r, DBAPIError) for r in outcomes) == 1


async def test_strict_dates_disabled_and_invalid_batch(
    governance, documents, monkeypatch
):
    http, _ = documents
    assert (
        await http.post(LOOKUP, json=query(governance, "2026-07-01T00:00:00"))
    ).status_code == 422
    for batch in (0, True, 2**63, None):
        assert (
            await http.post(REPLAY, json=query(governance) | {"batch": batch})
        ).status_code == 422
    monkeypatch.setattr(settings, "policy_lookup_enabled", False)
    assert (await http.post(LOOKUP, json=query(governance))).status_code == 404


async def test_minimal_issuer_and_runtime_roles(
    governance, publisher_url, db_session, evidence, worker_url, reviewed_url
):
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from rag.store.row_security import check_ingestion_role

    doc = await evidence(650)
    await db_session.execute(
        text("""INSERT INTO policy_publishers
        SELECT :scope,rolname,oid FROM pg_roles WHERE rolname=:login"""),
        {"scope": governance, "login": make_url(publisher_url).username},
    )
    await db_session.commit()
    engine = create_async_engine(publisher_url)
    try:
        async with AsyncSession(engine) as session:
            assert await issue(session, governance, 0, [term(doc)]) == 1
            with pytest.raises(DBAPIError):
                await session.execute(text("SELECT * FROM policy_batches"))
    finally:
        await engine.dispose()
    for url in (worker_url, reviewed_url):
        engine = create_async_engine(url)
        role = make_url(url).username
        # Disposable test roles have random alphanumeric names.
        try:
            await db_session.execute(
                text(f"GRANT UPDATE(frozen) ON policy_scopes TO {role}")
            )
            await db_session.commit()
            with pytest.raises(RuntimeError, match="independent"):
                await check_ingestion_role(engine, worker=url == worker_url)
        finally:
            await db_session.execute(
                text(f"REVOKE UPDATE(frozen) ON policy_scopes FROM {role}")
            )
            await db_session.commit()
            await engine.dispose()


async def test_replay_cannot_restore_department_access(
    governance, documents, db_session, evidence, grant_reader, monkeypatch
):
    from uuid import UUID

    monkeypatch.setattr(settings, "department_sharing_enabled", True)
    http, _ = documents
    doc = await evidence(550)
    await issue(db_session, governance, 0, [term(doc)])
    params = await grant_reader(UUID(doc["document_id"]))
    await db_session.execute(
        text(
            "INSERT INTO policy_auditors SELECT :scope,tenant_id,id FROM principals WHERE id=:reader"
        ),
        {"scope": governance, "reader": params["reader"]},
    )
    await db_session.commit()
    for expected in (200, 404):
        for route, extra in ((LOOKUP, {}), (REPLAY, {"batch": 1})):
            result = await http.post(
                route,
                json=query(governance) | extra,
                headers={"X-Authenticated-User": "reader"},
            )
            assert result.status_code == expected
        if expected == 200:
            await db_session.execute(text("DELETE FROM department_members"))
            await db_session.commit()


async def test_governance_functions_pin_trusted_schema(db_session):
    paths = (
        (
            await db_session.execute(
                text("""
        SELECT proconfig FROM pg_catalog.pg_proc
        WHERE pronamespace='public'::regnamespace AND prosecdef
        AND proname IN ('issue_policy','resolve_policy')
    """)
            )
        )
        .scalars()
        .all()
    )
    assert paths == [["search_path=pg_catalog, pg_temp"]] * 2
