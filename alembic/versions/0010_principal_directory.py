"""Quarantine pre-directory documents until the administrator verifies ownership."""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.principals (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            subject varchar(128) UNIQUE NOT NULL
                CHECK (subject ~ '^[A-Za-z0-9._:@-]{1,128}$'),
            active boolean NOT NULL DEFAULT true
        )
    """)
    op.execute("""
        CREATE FUNCTION public.prevent_principal_reuse() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND OLD.active AND NOT NEW.active
               AND (OLD.id, OLD.tenant_id, OLD.subject) =
                   (NEW.id, NEW.tenant_id, NEW.subject) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'principal cannot be reused';
        END $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_principal BEFORE UPDATE OR DELETE ON public.principals
        FOR EACH ROW EXECUTE FUNCTION public.prevent_principal_reuse()
    """)
    op.execute("""
        ALTER TABLE public.documents ADD COLUMN principal_id uuid
            REFERENCES public.principals(id)
    """)
    op.execute("""
        CREATE INDEX ix_documents_principal ON public.documents(principal_id)
        WHERE principal_id IS NOT NULL
    """)
    op.execute("""
        CREATE TABLE public.legacy_bindings (
            principal_id uuid PRIMARY KEY REFERENCES public.principals(id),
            legacy_owner varchar UNIQUE NOT NULL
        )
    """)
    # FOR SHARE needs UPDATE privileges. The API can only lock an active row,
    # never mutate the directory. Grant EXECUTE explicitly to the runtime role.
    op.execute("""
        CREATE FUNCTION public.lock_active_principal(target uuid) RETURNS boolean
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
            SELECT true FROM public.principals WHERE id=target AND active FOR SHARE
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.lock_active_principal(uuid) FROM PUBLIC")
    # SECURITY INVOKER. Only the migration administrator can write the mapping.
    op.execute("""
        CREATE FUNCTION public.bind_legacy_documents(old_owner text, target uuid, manifest uuid[])
        RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        DECLARE actual uuid[];
        BEGIN
            LOCK TABLE public.documents IN SHARE ROW EXCLUSIVE MODE;
            PERFORM 1 FROM public.principals WHERE id=target AND active FOR UPDATE;
            IF NOT FOUND OR EXISTS (SELECT FROM public.documents WHERE principal_id=target) THEN
                RAISE EXCEPTION 'target unavailable';
            END IF;
            IF EXISTS (SELECT FROM public.documents
                       WHERE owner_id=old_owner AND principal_id IS NOT NULL) THEN
                RAISE EXCEPTION 'mixed ownership';
            END IF;
            SELECT array_agg(id ORDER BY id) INTO actual FROM public.documents
                WHERE owner_id=old_owner AND principal_id IS NULL;
            IF actual IS NULL OR actual IS DISTINCT FROM
                ARRAY(SELECT unnest(manifest) ORDER BY 1) THEN
                RAISE EXCEPTION 'manifest mismatch';
            END IF;
            INSERT INTO public.legacy_bindings VALUES (target, old_owner);
            UPDATE public.documents SET principal_id=target
                WHERE owner_id=old_owner AND principal_id IS NULL;
        END $$
    """)
    op.execute(
        "REVOKE ALL ON FUNCTION public.bind_legacy_documents(text,uuid,uuid[]) FROM PUBLIC"
    )


def downgrade() -> None:
    # A legacy server would ignore the tenant boundary and revoked identities.
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM public.principals) THEN
            RAISE EXCEPTION 'cannot discard enrolled principals';
          END IF;
        END $$
    """)
    op.execute("DROP FUNCTION public.bind_legacy_documents(text,uuid,uuid[])")
    op.execute("DROP FUNCTION public.lock_active_principal(uuid)")
    op.execute("DROP TABLE public.legacy_bindings")
    op.execute("ALTER TABLE public.documents DROP COLUMN principal_id")
    op.execute("DROP TABLE public.principals")
    op.execute("DROP FUNCTION public.prevent_principal_reuse()")
