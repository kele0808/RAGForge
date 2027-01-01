"""Protect scope registration during transactional rollback."""

from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


async def test_downgrade_locks_before_checking_for_registrations(
    db_session, monkeypatch
):
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[2] / "alembic"))
    migration = scripts.get_revision("0017").module
    statements = []
    execute = migration.op.execute

    def record(sql):
        statements.append(sql.strip())
        return execute(sql)

    def downgrade(session):
        with Operations.context(MigrationContext.configure(session.connection())):
            monkeypatch.setattr(migration.op, "execute", record)
            migration.downgrade()

    await db_session.execute(
        text("""
        INSERT INTO policy_scopes(id,tenant_id,scope_key)
        VALUES (gen_random_uuid(),gen_random_uuid(),'protected')
    """)
    )
    async with db_session.begin_nested() as savepoint:
        with pytest.raises(DBAPIError, match="Archive governed"):
            await db_session.run_sync(downgrade)
        await savepoint.rollback()
    assert statements[0] == "LOCK TABLE public.policy_scopes IN ACCESS EXCLUSIVE MODE"
    assert await db_session.scalar(text("SELECT count(*) FROM policy_scopes")) == 1
