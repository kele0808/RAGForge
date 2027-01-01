"""Real RLS, signed schedules and date boundaries. No external models."""

from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import text

from rag.config import settings
from rag.store.jobs import authorize_batch, claim_job, publish
from rag.store.repository import NewChunk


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
async def publish_parts(db_session, register_source, directory):
    async def make(parts, owner="alice"):
        actor = directory[owner]
        reg = await register_source(actor, "\n".join(parts))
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


@pytest.fixture
async def evidence(publish_parts):
    async def lodging(value, owner="alice"):
        return await publish_parts([f"每晚限额{value}元。", "仅适用于标准房。"], owner)

    return lodging
