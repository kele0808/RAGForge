"""Create synthetic queue states without application data or remote calls."""

from uuid import uuid4

from sqlalchemy import text


async def seed(db_session, states):
    actor = uuid4()
    await db_session.execute(
        text("""
        INSERT INTO principals VALUES (:actor,gen_random_uuid(),'sensitive-person',true)
    """),
        {"actor": actor},
    )
    for bucket, restricted, state, batches in states:
        reg = uuid4()
        await db_session.execute(
            text("""
            INSERT INTO ingestion_sources(id,principal_id,bucket,object_key,version_id,
              source,raw_digest,review_digest,expires_at,evidence_only)
            VALUES (:reg,:actor,:bucket,'sensitive-key','v1','sensitive.md',
              repeat('b',64),repeat('c',64),now()+interval '1 hour',:restricted)
        """),
            {"reg": reg, "actor": actor, "bucket": bucket, "restricted": restricted},
        )
        await db_session.execute(
            text("""
            INSERT INTO ingestion_jobs(principal_id,registration_id,key_digest,state,batches,
              lease_until,created_at)
            VALUES (:actor,:reg,encode(sha256(uuid_send(:reg)),'hex'),:state,:batches,
              CASE WHEN :state='running' THEN now()-interval '1 minute' END,now()-interval '2 minutes')
        """),
            {"reg": reg, "actor": actor, "state": state, "batches": batches},
        )
    await db_session.commit()
