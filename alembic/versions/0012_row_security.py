"""Enforce tenant membership and document visibility below application queries."""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # PostgreSQL may reset a transaction-local custom setting to an empty string.
    op.execute("""
        CREATE FUNCTION public.rag_actor() RETURNS uuid
        LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
            SELECT id FROM public.principals
            WHERE active AND id=nullif(current_setting('rag.principal',true),'')::uuid
        $$
    """)
    op.execute("""
        CREATE POLICY read_documents ON public.documents FOR SELECT USING (
            status='ready' AND deleted_at IS NULL AND (
                principal_id=(SELECT public.rag_actor()) OR (
                    current_setting('rag.department',true)='on'
                    AND id IN (SELECT public.department_documents(public.rag_actor()))
                )
            )
        )
    """)
    op.execute("""
        CREATE POLICY insert_documents ON public.documents FOR INSERT WITH CHECK (
            status='ready' AND deleted_at IS NULL
            AND principal_id=(SELECT public.rag_actor())
            AND owner_id='principal/' || principal_id::text
        )
    """)
    # The subquery is subject to the document policy, even for direct block reads.
    op.execute("""
        CREATE POLICY read_chunks ON public.chunks FOR SELECT USING (
            EXISTS (SELECT FROM public.documents d WHERE d.id=document_id)
        )
    """)
    op.execute("""
        CREATE POLICY insert_chunks ON public.chunks FOR INSERT WITH CHECK (
            EXISTS (SELECT FROM public.documents d WHERE d.id=document_id
                    AND d.principal_id=(SELECT public.rag_actor()))
        )
    """)
    for table in ("documents", "chunks"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")

    # Only the table owner can reach deleted rows. Expose a boolean, never
    # their IDs, filenames, fingerprints or content, to the runtime login.
    op.execute("""
        CREATE FUNCTION public.upload_withdrawn(keys text[]) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
            SELECT EXISTS (
                SELECT FROM public.documents
                WHERE principal_id=(SELECT public.rag_actor())
                  AND upload_key=ANY(keys)
                  AND (deleted_at IS NOT NULL OR status<>'ready')
            )
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.withdraw_document(target uuid) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE actor uuid := public.rag_actor();
        BEGIN
            IF public.lock_active_principal(actor) IS NOT TRUE THEN RETURN false; END IF;
            UPDATE public.documents SET deleted_at=statement_timestamp()
            WHERE id=target AND principal_id=actor AND deleted_at IS NULL;
            RETURN FOUND;
        END $$
    """)
    for signature in _FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")


_FUNCTIONS = ("withdraw_document(uuid)", "upload_withdrawn(text[])", "rag_actor()")


def downgrade() -> None:
    for table in ("chunks", "documents"):
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
        for command in ("read", "insert"):
            op.execute(f"DROP POLICY {command}_{table} ON public.{table}")
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
