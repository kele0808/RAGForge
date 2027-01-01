"""Keep evidence-only registrations out of ordinary retrieval and model dispatch."""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def _source_reader(condition: str) -> None:
    # Preserve existing function grants. A pre-migration worker never sets the
    # transaction-local admission flag and must not receive an object key.
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.reviewed_source(reg uuid,actor uuid,allowed_bucket text)
        RETURNS SETOF public.ingestion_sources
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
           SELECT * FROM public.ingestion_sources WHERE id=reg AND principal_id=actor
             AND bucket=allowed_bucket AND revoked_at IS NULL AND expires_at>clock_timestamp()
             {condition}
             FOR SHARE
        $$
    """)


def upgrade() -> None:
    for table in ("ingestion_sources", "documents"):
        op.execute(
            f"ALTER TABLE public.{table} ADD COLUMN evidence_only boolean NOT NULL DEFAULT false"
        )
    op.execute("ALTER TABLE public.chunks ALTER COLUMN embedding DROP NOT NULL")
    _source_reader(
        "AND (NOT evidence_only OR current_setting('rag.evidence_access',true)='publish')"
    )
    op.execute("""
        CREATE POLICY restrict_evidence ON public.documents AS RESTRICTIVE
        FOR SELECT USING (
            NOT evidence_only OR (
                current_setting('rag.evidence_access',true)='lookup'
                AND has_function_privilege('public.resolve_policy(uuid,date,bigint)','EXECUTE')
            ) OR (
                current_setting('rag.evidence_access',true)='publish'
                AND has_function_privilege('public.reviewed_source(uuid,uuid,text)','EXECUTE')
            )
        )
    """)
    # An application cannot relabel a restricted job or publish it as an
    # indexed document. The source approval is already immutable (0015).
    op.execute("""
        CREATE FUNCTION public.guard_evidence_document() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
          IF TG_OP='UPDATE' AND (OLD.evidence_only,OLD.publication_job_id)
            IS DISTINCT FROM (NEW.evidence_only,NEW.publication_job_id) THEN
            RAISE EXCEPTION 'Immutable publication purpose';
          END IF;
          IF NEW.publication_job_id IS NULL THEN
            IF NEW.evidence_only THEN RAISE EXCEPTION 'Approval required'; END IF;
          ELSIF NOT EXISTS (
            SELECT FROM public.ingestion_jobs j
              JOIN public.ingestion_sources s ON s.id=j.registration_id
            WHERE j.id=NEW.publication_job_id AND s.evidence_only=NEW.evidence_only
              AND (NOT NEW.evidence_only OR j.batches=0)
          ) THEN RAISE EXCEPTION 'Publication purpose mismatch'; END IF;
          RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER guard_evidence_document AFTER INSERT OR UPDATE OF evidence_only,publication_job_id
        ON public.documents DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.guard_evidence_document()
    """)
    op.execute("""
        CREATE FUNCTION public.guard_evidence_chunk() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
          IF NOT EXISTS (
            SELECT FROM public.documents d WHERE d.id=NEW.document_id
              AND d.evidence_only=(NEW.embedding IS NULL)
              AND (NOT d.evidence_only OR NEW.tsv IS NULL)
          ) THEN RAISE EXCEPTION 'Invalid publication index'; END IF;
          RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER guard_evidence_chunk BEFORE INSERT OR UPDATE OF document_id,embedding,tsv
        ON public.chunks FOR EACH ROW EXECUTE FUNCTION public.guard_evidence_chunk()
    """)

    # The table owner creates the triggers. Other roles must not reuse their
    # privileged functions on unrelated relations.
    op.execute("""
        REVOKE ALL ON FUNCTION public.guard_evidence_document(),
            public.guard_evidence_chunk() FROM PUBLIC
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE public.ingestion_sources IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS(SELECT FROM public.ingestion_sources WHERE evidence_only) THEN
            RAISE EXCEPTION 'Archive restricted registrations before downgrade';
          END IF;
        END $$
    """)
    for name in ("chunk", "document"):
        op.execute(f"DROP TRIGGER guard_evidence_{name} ON public.{name}s")
        op.execute(f"DROP FUNCTION public.guard_evidence_{name}()")
    op.execute("DROP POLICY restrict_evidence ON public.documents")
    _source_reader("")
    op.execute("ALTER TABLE public.chunks ALTER COLUMN embedding SET NOT NULL")
    for table in ("documents", "ingestion_sources"):
        op.execute(f"ALTER TABLE public.{table} DROP COLUMN evidence_only")
