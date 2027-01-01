"""Owner-only status and cancellation without exposing queue metadata."""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION public.ingestion_receipt(target uuid, cancel_job boolean)
        RETURNS TABLE(job_id uuid, state text, document_id uuid)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE actor uuid := public.rag_actor();
        BEGIN
            IF cancel_job THEN
                UPDATE public.ingestion_jobs j SET state='cancelled', lease_until=NULL
                WHERE j.id=target AND j.principal_id=actor
                  AND j.state IN ('queued','running');
            END IF;
            RETURN QUERY SELECT j.id,
              CASE WHEN j.state='ready' AND d.id IS NULL THEN 'withdrawn' ELSE j.state END,
              d.id
            FROM public.ingestion_jobs j
            LEFT JOIN public.documents d ON d.id=j.document_id
              AND d.principal_id=actor AND d.status='ready' AND d.deleted_at IS NULL
            WHERE j.id=target AND j.principal_id=actor;
        END $$
    """)
    op.execute(
        "REVOKE ALL ON FUNCTION public.ingestion_receipt(uuid,boolean) FROM PUBLIC"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION public.ingestion_receipt(uuid,boolean)")
