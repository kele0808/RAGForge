"""Correlate bounded job reservations with local, payload-free SDK events."""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # At most 16 UUIDs per receipt. Historical counters have no known event IDs.
    op.execute("""
        ALTER TABLE public.ingestion_jobs
        ADD COLUMN batch_refs uuid[] NOT NULL DEFAULT '{}'
        CHECK (cardinality(batch_refs) <= batches)
    """)
    op.execute("""
        CREATE FUNCTION public.append_batch_reference() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
            IF NEW.batch_refs IS DISTINCT FROM OLD.batch_refs
                OR NEW.batches<>OLD.batches+1 OR OLD.state<>'running'
                OR NEW.state<>'running' OR OLD.lease_until<=clock_timestamp()
                OR cardinality(OLD.batch_refs)<>OLD.batches
            THEN RAISE EXCEPTION 'Invalid batch reservation'; END IF;
            NEW.batch_refs := array_append(OLD.batch_refs,gen_random_uuid());
            RETURN NEW;
        END $$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.append_batch_reference() FROM PUBLIC")
    op.execute("""
        CREATE TRIGGER append_batch_reference BEFORE UPDATE OF batches,batch_refs
        ON public.ingestion_jobs FOR EACH ROW EXECUTE FUNCTION public.append_batch_reference()
    """)
    op.execute("""
        CREATE FUNCTION public.ingestion_charge_batches(target_bucket text, target_job uuid)
        RETURNS TABLE(batch_number integer, request_id text)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp
        SET row_security=off AS $$
        BEGIN
            IF current_setting('transaction_isolation') <> 'read committed' THEN
                RAISE EXCEPTION 'Charge review requires READ COMMITTED' USING ERRCODE='25000';
            END IF;
            RETURN QUERY
                SELECT n, replace(j.batch_refs[n]::text,'-','')
                FROM public.ingestion_jobs j
                JOIN public.ingestion_sources s ON s.id=j.registration_id
                JOIN public.charge_reviewers a ON a.bucket=s.bucket COLLATE "C"
                JOIN pg_catalog.pg_roles r ON r.oid=a.login_oid AND r.rolname=a.login
                CROSS JOIN LATERAL generate_series(1,j.batches) n
                WHERE j.id=target_job AND a.login=session_user
                  AND a.bucket=target_bucket COLLATE "C"
                  AND j.state IN ('uncertain','cancelled')
                ORDER BY n;
        END $$
    """)
    op.execute(
        "REVOKE ALL ON FUNCTION public.ingestion_charge_batches(text,uuid) FROM PUBLIC"
    )


def downgrade() -> None:
    op.execute("LOCK TABLE public.ingestion_jobs IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.ingestion_jobs WHERE cardinality(batch_refs)>0) THEN
                RAISE EXCEPTION 'Archive batch references before downgrade';
            END IF;
        END $$
    """)
    op.execute("DROP FUNCTION public.ingestion_charge_batches(text,uuid)")
    op.execute("DROP TRIGGER append_batch_reference ON public.ingestion_jobs")
    op.execute("DROP FUNCTION public.append_batch_reference()")
    op.execute("ALTER TABLE public.ingestion_jobs DROP COLUMN batch_refs")
