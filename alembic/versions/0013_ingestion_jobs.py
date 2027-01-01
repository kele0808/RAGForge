"""Durable work receipts and fencing tokens, inaccessible to the API role."""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.ingestion_jobs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            principal_id uuid NOT NULL REFERENCES public.principals(id),
            registration_id uuid NOT NULL UNIQUE,
            key_digest text NOT NULL CHECK (key_digest ~ '^[0-9a-f]{64}$'),
            state text NOT NULL DEFAULT 'queued' CHECK (state IN
                ('queued','running','ready','failed','cancelled','uncertain')),
            attempt integer NOT NULL DEFAULT 0 CHECK (attempt BETWEEN 0 AND 3),
            lease_until timestamptz,
            batches integer NOT NULL DEFAULT 0 CHECK (batches BETWEEN 0 AND 16),
            document_id uuid UNIQUE REFERENCES public.documents(id),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(principal_id,key_digest),
            CHECK ((state='running') = (lease_until IS NOT NULL)),
            CHECK ((state='ready') = (document_id IS NOT NULL))
        )
    """)
    op.execute("REVOKE ALL ON public.ingestion_jobs FROM PUBLIC")
    op.execute("""
        CREATE INDEX ingestion_jobs_waiting ON public.ingestion_jobs(created_at,id)
        WHERE state IN ('queued','running')
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.ingestion_jobs) THEN
                RAISE EXCEPTION 'Archive and drain ingestion receipts before downgrade';
            END IF;
        END $$
    """)
    op.execute("DROP TABLE public.ingestion_jobs")
