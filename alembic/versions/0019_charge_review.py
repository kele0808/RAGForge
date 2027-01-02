"""Allow scoped, read-only inspection of terminal jobs with possible charges."""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.charge_reviewers (
            bucket text COLLATE "C" NOT NULL CHECK (length(bucket) BETWEEN 3 AND 63),
            login name NOT NULL,
            login_oid oid NOT NULL,
            PRIMARY KEY (login, bucket)
        )
    """)
    op.execute("REVOKE ALL ON public.charge_reviewers FROM PUBLIC")
    # Bind grants to the authenticated login and its OID. A newly created role
    # with a recycled name cannot inherit a previous reviewer's bucket grants.
    op.execute("""
        CREATE FUNCTION public.pending_ingestion_charges(
            target_bucket text, after_job uuid DEFAULT NULL, page_size integer DEFAULT 50
        ) RETURNS TABLE(job_id uuid, state text, reserved_batches integer, created_at timestamptz)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
        BEGIN
            -- A retained transaction snapshot can outlive a revocation.
            IF current_setting('transaction_isolation') <> 'read committed' THEN
                RAISE EXCEPTION 'Charge review requires READ COMMITTED' USING ERRCODE='25000';
            END IF;
            IF page_size IS NULL OR page_size NOT BETWEEN 1 AND 100 THEN
                RAISE EXCEPTION 'Invalid page size' USING ERRCODE='22023';
            END IF;
            IF NOT EXISTS (
                SELECT FROM public.charge_reviewers a
                JOIN pg_catalog.pg_roles r ON r.oid=a.login_oid AND r.rolname=a.login
                WHERE a.bucket=target_bucket COLLATE "C" AND a.login=session_user
            ) THEN RETURN; END IF;
            RETURN QUERY
                SELECT j.id,j.state,j.batches,j.created_at
                FROM public.ingestion_jobs j
                JOIN public.ingestion_sources s ON s.id=j.registration_id
                WHERE s.bucket=target_bucket COLLATE "C"
                  AND (j.state='uncertain' OR (j.state='cancelled' AND j.batches>0))
                  AND (after_job IS NULL OR j.id>after_job)
                ORDER BY j.id LIMIT page_size;
        END $$
    """)
    op.execute("""
        REVOKE ALL ON FUNCTION public.pending_ingestion_charges(text,uuid,integer) FROM PUBLIC
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE public.charge_reviewers IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.charge_reviewers) THEN
                RAISE EXCEPTION 'Revoke charge review grants before downgrade';
            END IF;
        END $$
    """)
    op.execute("DROP FUNCTION public.pending_ingestion_charges(text,uuid,integer)")
    op.execute("DROP TABLE public.charge_reviewers")
