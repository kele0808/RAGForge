"""Verify downgrade safety with a transaction-local PostgreSQL table."""

from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


async def test_soft_deletion_round_trip(db_session):
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[2] / "alembic"))
    migration = scripts.get_revision("0003").module

    def migrate(session, step):
        with Operations.context(MigrationContext.configure(session.connection())):
            step()

    # PostgreSQL resolves the temporary table first. Never change public.documents.
    await db_session.execute(
        text("CREATE TEMP TABLE documents (id int) ON COMMIT DROP")
    )
    await db_session.execute(text("INSERT INTO documents VALUES (1)"))
    await db_session.run_sync(migrate, migration.upgrade)
    assert await db_session.scalar(text("SELECT deleted_at IS NULL FROM documents"))

    async with db_session.begin_nested() as savepoint:
        await db_session.execute(text("UPDATE documents SET deleted_at = now()"))
        with pytest.raises(DBAPIError, match="soft-deleted"):
            await db_session.run_sync(migrate, migration.downgrade)
        await savepoint.rollback()

    await db_session.run_sync(migrate, migration.downgrade)
    assert (await db_session.execute(text("SELECT * FROM documents"))).one() == (1,)
