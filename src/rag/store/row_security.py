"""Request-local database identity. Never set a connection-wide default."""

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import Session, SessionTransaction

from rag.store.directory import InactivePrincipal, principal_id

DEPARTMENT_READER = "department_reader"


def bind_transactions(session: AsyncSession, owner: str) -> None:
    """Install once after gateway resolution, before any business transaction."""
    actor = principal_id(owner)
    if actor is None or session.in_transaction():
        raise InactivePrincipal

    @event.listens_for(session.sync_session, "after_begin")
    def set_identity(
        current: Session, transaction: SessionTransaction, connection: Connection
    ) -> None:
        if transaction.nested:
            return
        # Routes finalize history scope before the first business SQL statement.
        shared = current.info.get(DEPARTMENT_READER) == actor
        connection.execute(
            text(
                "SELECT set_config('rag.principal', :actor, true), "
                "set_config('rag.department', :scope, true)"
            ),
            {"actor": str(actor), "scope": "on" if shared else "off"},
        )


async def check_runtime_role(engine: AsyncEngine) -> None:
    """Check effective row security as well as roles the login could assume."""
    async with engine.connect() as connection:
        safe = await connection.scalar(
            text("""
            SELECT current_user = session_user
              AND current_setting('row_security') = 'on'
              AND NOT EXISTS (
                  SELECT FROM pg_catalog.pg_roles r
                  WHERE (r.rolsuper OR r.rolbypassrls OR r.rolcreaterole)
                    AND pg_has_role(current_user, r.oid, 'MEMBER')
              )
              AND has_table_privilege('public.principals','SELECT')
              AND has_table_privilege('public.legacy_bindings','SELECT')
              AND NOT EXISTS (
                  SELECT FROM unnest(ARRAY[
                      'public.principals', 'public.legacy_bindings',
                      'public.department_members', 'public.departments',
                      'public.department_managers', 'public.department_grants'
                  ]::regclass[]) AS t(id)
                  WHERE has_any_column_privilege(t.id, 'INSERT,UPDATE')
                     OR has_table_privilege(t.id, 'DELETE,TRUNCATE')
                     OR pg_has_role(current_user,
                         (SELECT relowner FROM pg_catalog.pg_class WHERE oid=t.id), 'MEMBER')
              )
              AND NOT EXISTS (
                  SELECT FROM unnest(ARRAY[
                      'public.lock_active_principal(uuid)', 'public.rag_actor()',
                      'public.department_documents(uuid)', 'public.withdraw_document(uuid)',
                      'public.upload_withdrawn(text[])'
                  ]) AS f(signature)
                  WHERE NOT has_function_privilege(f.signature, 'EXECUTE')
              )
              AND NOT has_function_privilege(
                  'public.grant_department_read(uuid,uuid,timestamptz,timestamptz,text)', 'EXECUTE')
              AND NOT has_function_privilege('public.revoke_department_read(uuid,text)', 'EXECUTE')
              AND count(*) = 2
              AND bool_and(
                  row_security_active(c.oid)
                  AND NOT pg_has_role(current_user, c.relowner, 'MEMBER')
                  AND NOT has_table_privilege(c.oid, 'DELETE,TRUNCATE')
                  AND NOT has_any_column_privilege(c.oid, 'UPDATE')
                  AND has_table_privilege(c.oid, 'SELECT')
                  AND has_table_privilege(c.oid, 'INSERT')
              )
            FROM pg_catalog.pg_class c
            WHERE c.oid IN ('public.documents'::regclass,'public.chunks'::regclass)
        """)
        )
    if not safe:
        raise RuntimeError("API database role does not enforce row security")
