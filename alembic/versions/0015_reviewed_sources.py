"""Immutable source approvals and narrow entry points for the API and worker."""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.ingestion_sources (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          principal_id uuid NOT NULL REFERENCES public.principals(id),
          bucket text NOT NULL CHECK(length(bucket) BETWEEN 3 AND 63),
          object_key text NOT NULL CHECK(octet_length(object_key) BETWEEN 1 AND 1024),
          version_id text NOT NULL CHECK(length(trim(version_id)) BETWEEN 1 AND 1024
                                         AND lower(trim(version_id)) <> 'null'),
          source text NOT NULL CHECK(octet_length(source) BETWEEN 1 AND 255),
          raw_digest text NOT NULL CHECK(raw_digest ~ '^[0-9a-f]{64}$'),
          review_digest text NOT NULL CHECK(review_digest ~ '^[0-9a-f]{64}$'),
          reviewer name NOT NULL DEFAULT session_user,
          approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
          expires_at timestamptz NOT NULL CHECK(expires_at>approved_at AND isfinite(expires_at)),
          revoked_at timestamptz,
          UNIQUE (id,principal_id)
        )
    """)
    op.execute("REVOKE ALL ON public.ingestion_sources FROM PUBLIC")
    op.execute("""
        ALTER TABLE public.ingestion_jobs ADD CONSTRAINT job_source_owner
        FOREIGN KEY(registration_id,principal_id) REFERENCES public.ingestion_sources(id,principal_id)
    """)
    op.execute("""
        CREATE FUNCTION public.guard_source() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
          IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL
             OR (to_jsonb(NEW)-'revoked_at') <> (to_jsonb(OLD)-'revoked_at')
          THEN RAISE EXCEPTION 'Immutable approval'; END IF;
          NEW.revoked_at=clock_timestamp();
          RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_registration BEFORE UPDATE ON public.ingestion_sources
        FOR EACH ROW EXECUTE FUNCTION public.guard_source()
    """)
    op.execute("""
        CREATE FUNCTION public.accept_ingestion(reg uuid, digest text, allowed_bucket text)
        RETURNS TABLE(job uuid, result integer)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE actor uuid := public.rag_actor(); prior public.ingestion_jobs;
        BEGIN
          IF public.lock_active_principal(actor) IS NOT TRUE THEN RETURN; END IF;
          SELECT * INTO prior FROM public.ingestion_jobs WHERE principal_id=actor AND key_digest=digest;
          IF FOUND THEN
            RETURN QUERY SELECT prior.id, CASE WHEN prior.registration_id=reg THEN 202 ELSE 422 END;
            RETURN;
          END IF;
          PERFORM FROM public.ingestion_sources WHERE id=reg AND principal_id=actor
            AND bucket=allowed_bucket AND revoked_at IS NULL AND expires_at>clock_timestamp() FOR SHARE;
          IF NOT FOUND THEN RETURN; END IF;
          INSERT INTO public.ingestion_jobs(principal_id,registration_id,key_digest)
            VALUES(actor,reg,digest) ON CONFLICT DO NOTHING;
          SELECT * INTO prior FROM public.ingestion_jobs WHERE principal_id=actor AND key_digest=digest;
          RETURN QUERY SELECT prior.id, CASE WHEN prior.id IS NULL THEN 409
            WHEN prior.registration_id<>reg THEN 422 ELSE 202 END;
        END $$
    """)
    op.execute("""
        CREATE FUNCTION public.reviewed_source(reg uuid,actor uuid,allowed_bucket text)
        RETURNS SETOF public.ingestion_sources
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
           SELECT * FROM public.ingestion_sources WHERE id=reg AND principal_id=actor
             AND bucket=allowed_bucket AND revoked_at IS NULL AND expires_at>clock_timestamp()
             FOR SHARE
        $$
    """)
    for name in ("accept_ingestion(uuid,text,text)", "reviewed_source(uuid,uuid,text)"):
        op.execute(f"REVOKE ALL ON FUNCTION public.{name} FROM PUBLIC")


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
          IF EXISTS(SELECT FROM public.ingestion_sources) THEN
            RAISE EXCEPTION 'Archive and drain approvals before downgrade';
          END IF;
        END $$
    """)
    op.execute("DROP FUNCTION public.reviewed_source(uuid,uuid,text)")
    op.execute("DROP FUNCTION public.accept_ingestion(uuid,text,text)")
    op.execute("ALTER TABLE public.ingestion_jobs DROP CONSTRAINT job_source_owner")
    op.execute("DROP TABLE public.ingestion_sources")
    op.execute("DROP FUNCTION public.guard_source()")
