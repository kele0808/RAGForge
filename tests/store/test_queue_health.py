"""Operational reports must not expose principals, objects or request data."""

import json
from uuid import uuid4

from sqlalchemy import text

from rag.store.queue_health import inspect_queue, main, needs_attention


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


async def test_independent_backlogs_and_actionable_exit_codes(
    db_session, monkeypatch, capsys
):
    from rag.config import settings

    bucket = "sensitive-bucket"
    monkeypatch.setattr(settings, "ingestion_bucket", bucket)
    await seed(
        db_session,
        [
            (bucket, False, "queued", 0),
            (bucket, True, "running", 0),
            (bucket, False, "uncertain", 3),
            ("other", True, "queued", 0),
        ],
    )
    report = await inspect_queue(db_session.bind, bucket)
    assert report["indexed"]["oldest_wait_seconds"] >= 120
    assert report["indexed"]["queued"] == 1
    assert report["indexed"]["uncertain"] == 1
    assert report["indexed"]["reserved_batches"] == 3
    assert report["evidence_only"] == {
        "queued": 0,
        "oldest_wait_seconds": 0,
        "running": 0,
        "expired": 1,
        "uncertain": 0,
        "reserved_batches": 0,
    }
    assert needs_attention(report, 9999)
    assert await main(["--max-wait-seconds", "300"]) == 1
    output = capsys.readouterr().out
    assert "sensitive" not in output
    assert set(json.loads(output)) == {"indexed", "evidence_only"}


async def test_wait_threshold_and_empty_groups(db_session):
    report = await inspect_queue(db_session.bind, "sample")
    assert not needs_attention(report, 1)
    await seed(db_session, [("sample", False, "queued", 0)])
    report = await inspect_queue(db_session.bind, "sample")
    age = report["indexed"]["oldest_wait_seconds"]
    assert needs_attention(report, age)
    assert not needs_attention(report, age + 1)


async def test_failure_is_not_empty_queue(reviewed_url, monkeypatch, capsys):
    from rag.config import settings

    monkeypatch.setattr(settings, "database_url", reviewed_url)
    monkeypatch.setattr(settings, "ingestion_bucket", "sensitive-bucket")
    assert await main([]) == 2
    output = capsys.readouterr()
    assert not output.out and output.err == "Queue inspection unavailable\n"


async def test_monitor_sees_committed_state_during_worker_update(
    db_session, monitor_url
):
    from sqlalchemy.ext.asyncio import create_async_engine

    await seed(db_session, [("sample", True, "queued", 0)])
    engine = create_async_engine(monitor_url)
    try:
        async with db_session.begin():
            await db_session.execute(
                text("""
                UPDATE ingestion_jobs SET state='running',lease_until=now()+interval '1 hour'
            """)
            )
            before = await inspect_queue(engine, "sample")
            assert before["evidence_only"]["queued"] == 1
            assert before["evidence_only"]["running"] == 0
        after = await inspect_queue(engine, "sample")
        assert after["evidence_only"]["running"] == 1
        assert after["evidence_only"]["queued"] == 0
    finally:
        await engine.dispose()


def test_bad_configuration_is_sanitized(monkeypatch):
    import subprocess
    import sys

    monkeypatch.setenv("INGESTION_BUCKET", "sensitive-invalid-bucket/")
    run = subprocess.run(
        [sys.executable, "-m", "rag.store.queue_health"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert run.returncode == 2
    assert run.stdout == "" and run.stderr == "Queue inspection unavailable\n"


async def test_malformed_arguments_are_not_echoed(capsys):
    import pytest

    with pytest.raises(SystemExit) as error:
        await main(["--max-wait-seconds", "sensitive-example"])
    assert error.value.code == 2
    assert "sensitive-example" not in capsys.readouterr().err


async def test_monitor_never_connects_with_implicit_development_credentials(
    monkeypatch,
):
    from unittest.mock import Mock

    from rag import config
    from rag.store import queue_health

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(
        config, "settings", config.Settings(_env_file=None, ingestion_bucket="sample")
    )
    factory = Mock(side_effect=AssertionError("Unexpected connection"))
    monkeypatch.setattr(queue_health, "create_runtime_engine", factory)
    assert await main([]) == 2
    factory.assert_not_called()
