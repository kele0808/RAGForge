"""Tenant-constrained, document-specific read grants managed outside HTTP."""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Composite keys constrain both ends of the grant, including imported rows.
    op.execute(
        "ALTER TABLE public.principals ADD CONSTRAINT uq_principal_tenant UNIQUE (tenant_id,id)"
    )
    op.execute(
        "ALTER TABLE public.documents ADD CONSTRAINT uq_document_owner UNIQUE (id,principal_id)"
    )
    op.execute("""
        CREATE TABLE public.departments (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, UNIQUE (id,tenant_id)
        )
    """)
    op.execute("""
        CREATE TABLE public.department_members (
            department_id uuid, tenant_id uuid NOT NULL, principal_id uuid,
            PRIMARY KEY (principal_id,department_id),
            FOREIGN KEY (department_id,tenant_id) REFERENCES public.departments(id,tenant_id),
            FOREIGN KEY (tenant_id,principal_id) REFERENCES public.principals(tenant_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE public.department_managers (
            department_id uuid, tenant_id uuid NOT NULL, owner_id uuid, login name, login_oid oid NOT NULL,
            PRIMARY KEY (department_id,owner_id,login),
            FOREIGN KEY (department_id,tenant_id) REFERENCES public.departments(id,tenant_id),
            FOREIGN KEY (tenant_id,owner_id) REFERENCES public.principals(tenant_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE public.department_grants (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            department_id uuid NOT NULL, tenant_id uuid NOT NULL,
            owner_id uuid NOT NULL, document_id uuid NOT NULL,
            starts_at timestamptz NOT NULL, ends_at timestamptz NOT NULL,
            issued_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            issued_by name NOT NULL, reason text NOT NULL,
            revoked_at timestamptz, revoked_by name, revocation_reason text,
            CHECK (isfinite(starts_at) AND isfinite(ends_at) AND starts_at < ends_at),
            CHECK (length(btrim(reason)) BETWEEN 1 AND 512),
            FOREIGN KEY (department_id,tenant_id) REFERENCES public.departments(id,tenant_id),
            FOREIGN KEY (tenant_id,owner_id) REFERENCES public.principals(tenant_id,id),
            FOREIGN KEY (document_id,owner_id) REFERENCES public.documents(id,principal_id)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_department_open_grant ON public.department_grants
        (department_id,document_id) WHERE revoked_at IS NULL
    """)
    op.execute("""
        CREATE INDEX ix_live_department_grants ON public.department_grants
        (department_id,ends_at,document_id) WHERE revoked_at IS NULL
    """)
    # session_user is the dedicated administrator login, never an HTTP parameter.
    op.execute("""
        CREATE FUNCTION public.grant_department_read(dept uuid, doc uuid,
            valid_from timestamptz, valid_to timestamptz, why text)
        RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE scope public.department_managers%ROWTYPE;
                result uuid;
        BEGIN
            SELECT m.* INTO scope FROM public.department_managers m
            JOIN public.documents d ON d.principal_id=m.owner_id
            JOIN public.principals p ON p.id=m.owner_id
            WHERE m.department_id=dept AND m.login=session_user AND m.login_oid=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=session_user) AND d.id=doc
              AND d.deleted_at IS NULL AND d.status='ready' AND p.active
            FOR SHARE OF m,d,p;
            IF NOT FOUND THEN RAISE EXCEPTION 'grant denied'; END IF;
            INSERT INTO public.department_grants
                (department_id,tenant_id,owner_id,document_id,starts_at,ends_at,issued_by,reason)
            VALUES (dept,scope.tenant_id,scope.owner_id,doc,valid_from,valid_to,session_user,why)
            RETURNING id INTO result;
            RETURN result;
        END $$
    """)
    op.execute("""
        CREATE FUNCTION public.revoke_department_read(target uuid, why text)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM 1 FROM public.department_managers m
            JOIN public.department_grants g ON g.department_id=m.department_id
                AND g.owner_id=m.owner_id
            WHERE m.login=session_user AND m.login_oid=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=session_user) AND g.id=target FOR SHARE OF m;
            IF NOT FOUND OR why IS NULL OR length(btrim(why)) NOT BETWEEN 1 AND 512
                THEN RAISE EXCEPTION 'revocation denied'; END IF;
            UPDATE public.department_grants SET revoked_at=clock_timestamp(),
                revoked_by=session_user, revocation_reason=why
            WHERE id=target AND revoked_at IS NULL;
        END $$
    """)
    # A set subquery avoids a privileged function call per document. Membership
    # is evaluated at the current statement snapshot, never cached across requests.
    op.execute("""
        CREATE FUNCTION public.department_documents(reader uuid)
        RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
            SELECT g.document_id FROM public.department_members m
            JOIN public.principals r ON r.id=m.principal_id AND r.active
            JOIN public.department_grants g ON g.department_id=m.department_id
                AND g.tenant_id=m.tenant_id
            JOIN public.principals p ON p.id=g.owner_id AND p.active
            WHERE m.principal_id=reader AND g.revoked_at IS NULL
              AND g.starts_at <= statement_timestamp() AND statement_timestamp() < g.ends_at
        $$
    """)
    for signature in _FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")


_FUNCTIONS = (
    "grant_department_read(uuid,uuid,timestamptz,timestamptz,text)",
    "revoke_department_read(uuid,text)",
    "department_documents(uuid)",
)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM public.departments) THEN
                RAISE EXCEPTION 'cannot discard department directory or grant history';
            END IF;
        END $$
    """)
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
    op.execute(
        "DROP TABLE public.department_grants, public.department_members, public.department_managers"
    )
    op.execute("DROP TABLE public.departments")
    op.execute("ALTER TABLE public.documents DROP CONSTRAINT uq_document_owner")
    op.execute("ALTER TABLE public.principals DROP CONSTRAINT uq_principal_tenant")
