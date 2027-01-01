"""Bind each approved document to its own successfully committed job."""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.ingestion_jobs ADD CONSTRAINT uq_job_publication
          UNIQUE (id, document_id, principal_id)
    """)
    op.execute("""
        ALTER TABLE public.documents ADD COLUMN publication_job_id uuid,
          ADD CONSTRAINT publication_requires_principal
          CHECK (publication_job_id IS NULL OR principal_id IS NOT NULL)
    """)
    # Do not promote a same-name upload, a legacy owner or an incomplete job.
    op.execute("""
        UPDATE public.documents AS d SET publication_job_id = j.id
        FROM public.ingestion_jobs j
        JOIN public.ingestion_sources s
          ON (s.id,s.principal_id)=(j.registration_id,j.principal_id)
        WHERE j.state='ready' AND j.attempt>0 AND j.batches>0
          AND d.id=j.document_id AND d.principal_id=j.principal_id
          AND d.owner_id='principal/' || j.principal_id::text AND d.source=s.source
    """)
    # 0013 guarantees a non-null job.document_id iff the job is ready.
    # The worker flushes the document first and completes the receipt second.
    op.execute("""
        ALTER TABLE public.documents ADD CONSTRAINT fk_document_publication
          FOREIGN KEY (publication_job_id,id,principal_id)
          REFERENCES public.ingestion_jobs(id,document_id,principal_id)
          DEFERRABLE INITIALLY DEFERRED
    """)
    # API logins without INSERT cannot opt out by changing a session setting.
    # Publication needs SELECT visibility for INSERT RETURNING and chunk RLS.
    op.execute("""
        CREATE POLICY require_publication ON public.documents AS RESTRICTIVE
        FOR SELECT USING (
            publication_job_id IS NOT NULL
            OR (SELECT has_table_privilege('public.documents','INSERT'))
        )
    """)


def downgrade() -> None:
    op.execute("DROP POLICY require_publication ON public.documents")
    op.execute("ALTER TABLE public.documents DROP COLUMN publication_job_id")
    op.execute("ALTER TABLE public.ingestion_jobs DROP CONSTRAINT uq_job_publication")
