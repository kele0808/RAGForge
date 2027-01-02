"""Request-local database identity. Never set a connection-wide default."""

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession
from sqlalchemy.orm import Session, SessionTransaction

from rag.config import settings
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


async def check_runtime_role(engine: AsyncEngine, *, worker: bool = False) -> None:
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
                  WHERE has_function_privilege(f.signature, 'EXECUTE') <>
                    (NOT :worker OR f.signature NOT IN ('public.withdraw_document(uuid)','public.upload_withdrawn(text[])'))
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
                  AND CASE WHEN :reviewed
                    THEN NOT has_any_column_privilege(c.oid,'INSERT')
                    ELSE has_table_privilege(c.oid,'INSERT')
                  END
              )
            FROM pg_catalog.pg_class c
            WHERE c.oid IN ('public.documents'::regclass,'public.chunks'::regclass)
        """),
            {"worker": worker, "reviewed": settings.reviewed_only and not worker},
        )
    if not safe:
        raise RuntimeError(
            "API database role does not enforce row security or ingestion policy"
        )


async def check_publication_schema(connection: AsyncConnection) -> None:
    """Fail closed on missing migration or a same-name policy with weaker rules."""
    # Pin the deparsed expression for supported PostgreSQL 16 deployments.
    # Compare exact whitespace too, since stripping it can change SQL literals.
    expected = (
        "((publication_job_id IS NOT NULL) OR ( SELECT "
        "has_table_privilege('public.documents'::text, 'INSERT'::text) AS has_table_privilege))"
    )
    evidence = (
        "((NOT evidence_only) OR ((current_setting('rag.evidence_access'::text, true) = 'lookup'::text) "
        "AND has_function_privilege('public.resolve_policy(uuid,date,bigint)'::text, 'EXECUTE'::text)) "
        "OR ((current_setting('rag.evidence_access'::text, true) = 'publish'::text) "
        "AND has_function_privilege('public.reviewed_source(uuid,uuid,text)'::text, 'EXECUTE'::text)))"
    )
    valid = await connection.scalar(
        text("""
        SELECT EXISTS (
            SELECT FROM pg_catalog.pg_policy
            WHERE polrelid='public.documents'::regclass AND polname='require_publication'
              AND polcmd='r' AND NOT polpermissive AND polroles=ARRAY[0::oid]
              AND pg_catalog.pg_get_expr(polqual,polrelid)=:predicate
        ) AND EXISTS (
            SELECT FROM pg_catalog.pg_policy
            WHERE polrelid='public.documents'::regclass AND polname='restrict_evidence'
              AND polcmd='r' AND NOT polpermissive AND polroles=ARRAY[0::oid]
              AND pg_catalog.pg_get_expr(polqual,polrelid)=:evidence
        ) AND 2=(
            SELECT count(*) FROM pg_catalog.pg_trigger
            WHERE tgenabled IN ('O','A') AND (tgrelid,tgname,tgfoid) IN (
              ('public.documents'::regclass,'guard_evidence_document','public.guard_evidence_document()'::regprocedure),
              ('public.chunks'::regclass,'guard_evidence_chunk','public.guard_evidence_chunk()'::regprocedure)
            )
        ) AND EXISTS (
            SELECT FROM pg_catalog.pg_constraint c
            WHERE conrelid='public.documents'::regclass AND conname='fk_document_publication'
              AND confrelid='public.ingestion_jobs'::regclass AND contype='f'
              AND convalidated AND condeferrable AND condeferred
              AND (SELECT array_agg(a.attname::text ORDER BY k.n)
                   FROM unnest(c.conkey) WITH ORDINALITY k(id,n)
                   JOIN pg_catalog.pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=k.id)
                  = ARRAY['publication_job_id','id','principal_id']
              AND (SELECT array_agg(a.attname::text ORDER BY k.n)
                   FROM unnest(c.confkey) WITH ORDINALITY k(id,n)
                   JOIN pg_catalog.pg_attribute a ON a.attrelid=c.confrelid AND a.attnum=k.id)
                  = ARRAY['id','document_id','principal_id']
        )
    """),
        {"predicate": expected, "evidence": evidence},
    )
    if not valid:
        raise RuntimeError("Invalid publication policy or receipt constraint")


async def check_ingestion_role(engine: AsyncEngine, *, worker: bool) -> None:
    """Queue workers, reviewers and HTTP logins must be separate roles."""
    await check_runtime_role(engine, worker=worker)
    async with engine.connect() as connection:
        await check_publication_schema(connection)
        safe = await connection.scalar(
            text("""
            SELECT NOT EXISTS (
                -- A non-inherited membership can conceal additional SET ROLE privileges.
                SELECT FROM pg_catalog.pg_roles r
                WHERE pg_has_role(current_user,r.oid,'MEMBER')
                  AND NOT pg_has_role(current_user,r.oid,'USAGE')
              )
              AND NOT has_function_privilege(
                  'public.pending_ingestion_charges(text,uuid,integer)','EXECUTE')
              AND NOT has_function_privilege('public.ingestion_charge_batches(text,uuid)','EXECUTE')
              AND EXISTS (
                  SELECT FROM pg_catalog.pg_trigger
                  WHERE tgrelid='public.ingestion_jobs'::regclass AND tgname='append_batch_reference'
                    AND tgfoid='public.append_batch_reference()'::regprocedure AND tgenabled IN ('O','A')
              )
              AND NOT has_any_column_privilege('public.charge_reviewers','SELECT,INSERT,UPDATE')
              AND NOT has_table_privilege('public.charge_reviewers','DELETE,TRUNCATE,TRIGGER')
              AND NOT pg_has_role(current_user, (SELECT relowner FROM pg_catalog.pg_class
                  WHERE oid='public.charge_reviewers'::regclass),'MEMBER')
              AND NOT has_any_column_privilege('public.ingestion_sources','INSERT,UPDATE')
              AND NOT EXISTS (
                SELECT FROM pg_catalog.pg_attribute WHERE attrelid='public.ingestion_sources'::regclass
                AND attnum>0 AND NOT attisdropped AND
                  has_column_privilege(attrelid,attnum,'SELECT')<>(:worker AND attname IN ('id','bucket','evidence_only'))
              )
              AND NOT has_table_privilege('public.ingestion_sources','DELETE,TRUNCATE,TRIGGER')
              AND NOT has_table_privilege('public.ingestion_jobs','DELETE,TRUNCATE,TRIGGER')
              AND NOT has_any_column_privilege('public.ingestion_jobs','INSERT')
              AND has_function_privilege('public.reviewed_source(uuid,uuid,text)','EXECUTE')=:worker
              AND has_function_privilege('public.ingestion_receipt(uuid,boolean)','EXECUTE')<>:worker
              AND has_function_privilege('public.accept_ingestion(uuid,text,text)','EXECUTE')<>:worker
              AND NOT EXISTS (
                SELECT FROM pg_catalog.pg_attribute WHERE attrelid='public.ingestion_jobs'::regclass
                AND attnum>0 AND NOT attisdropped AND (
                  has_column_privilege(attrelid,attnum,'SELECT')<>:worker
                  OR has_column_privilege(attrelid,attnum,'UPDATE')<>
                    (:worker AND attname IN ('state','attempt','lease_until','batches','document_id'))
                )
              )
        """),
            {"worker": worker},
        )
    if not safe:
        raise RuntimeError("Invalid ingestion role separation")

    await _check_policy_role(engine, worker=worker)


async def _check_policy_role(engine: AsyncEngine, *, worker: bool) -> None:
    """The application can resolve a schedule but cannot edit or sign one."""
    async with engine.connect() as connection:
        safe = await connection.scalar(
            text("""
          SELECT (NOT :required OR has_function_privilege('public.resolve_policy(uuid,date,bigint)','EXECUTE'))
            AND (NOT :worker OR NOT has_function_privilege('public.resolve_policy(uuid,date,bigint)','EXECUTE'))
            AND NOT has_function_privilege('public.issue_policy(uuid,bigint,uuid,jsonb,text)','EXECUTE')
            AND NOT EXISTS (
              SELECT FROM unnest(ARRAY['public.policy_scopes','public.policy_batches',
                'public.policy_publishers','public.policy_auditors']::regclass[]) t(id)
              WHERE has_any_column_privilege(t.id,'SELECT,INSERT,UPDATE')
                OR has_table_privilege(t.id,'DELETE,TRUNCATE,TRIGGER')
                OR pg_has_role(current_user,(SELECT relowner FROM pg_class WHERE oid=t.id),'MEMBER')
            )
        """),
            {
                "required": settings.policy_lookup_enabled and not worker,
                "worker": worker,
            },
        )
    if not safe:
        raise RuntimeError("Policy governance requires an independent publisher")
