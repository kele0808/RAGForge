"""Append-only policy batches and scoped publisher and auditor authorization."""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.policy_scopes (
          id uuid PRIMARY KEY, tenant_id uuid NOT NULL,
          scope_key text NOT NULL CHECK (length(btrim(scope_key)) BETWEEN 1 AND 160),
          current_batch bigint NOT NULL DEFAULT 0 CHECK (current_batch>=0),
          frozen boolean NOT NULL DEFAULT false,
          UNIQUE(tenant_id,scope_key), UNIQUE(id,tenant_id)
        )
    """)
    op.execute("""
        CREATE TABLE public.policy_publishers (
          scope_id uuid REFERENCES public.policy_scopes(id),
          login name NOT NULL, login_oid oid NOT NULL,
          PRIMARY KEY(scope_id,login)
        )
    """)
    op.execute("""
        CREATE TABLE public.policy_auditors (
          scope_id uuid,tenant_id uuid NOT NULL,principal_id uuid,
          PRIMARY KEY(scope_id,principal_id),
          FOREIGN KEY(scope_id,tenant_id) REFERENCES public.policy_scopes(id,tenant_id),
          FOREIGN KEY(tenant_id,principal_id) REFERENCES public.principals(tenant_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE public.policy_batches (
          scope_id uuid REFERENCES public.policy_scopes(id),
          batch bigint CHECK(batch>0), request_key uuid NOT NULL,
          publisher name NOT NULL, publisher_oid oid NOT NULL,
          issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
          reason text NOT NULL CHECK(length(btrim(reason)) BETWEEN 1 AND 512),
          schedule jsonb NOT NULL CHECK(jsonb_array_length(schedule)<=64),
          PRIMARY KEY(scope_id,batch), UNIQUE(scope_id,request_key)
        )
    """)
    op.execute("""
        REVOKE ALL ON public.policy_scopes, public.policy_publishers,
          public.policy_auditors, public.policy_batches FROM PUBLIC
    """)
    op.execute(_ISSUE)
    op.execute(_RESOLVE)
    for signature in _FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")


_FUNCTIONS = (
    "issue_policy(uuid,bigint,uuid,jsonb,text)",
    "resolve_policy(uuid,date,bigint)",
)

# Scope lock serializes first publication, corrections and stops. JSONB preserves
# evidence order and lets exact request replays compare the complete intent.
_ISSUE = """
CREATE FUNCTION public.issue_policy(target uuid, baseline bigint, token uuid, entries jsonb, why text)
RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    scope public.policy_scopes;
    prior public.policy_batches;
    publisher_id oid;
    item jsonb;
    proof jsonb;
    first_day date;
    last_day date;
    seen integer := 0;
    ids uuid[];
    doc uuid;
BEGIN
    SELECT * INTO scope FROM public.policy_scopes WHERE id=target FOR UPDATE;
    IF NOT FOUND OR scope.frozen THEN RAISE EXCEPTION 'Scope unavailable'; END IF;
    SELECT login_oid INTO publisher_id FROM public.policy_publishers
      WHERE scope_id=target AND login=session_user AND login_oid=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=session_user)
      FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Publisher unavailable'; END IF;
    SELECT * INTO prior FROM public.policy_batches WHERE scope_id=target AND request_key=token;
    IF FOUND THEN
        IF prior.publisher_oid=publisher_id AND prior.publisher=session_user
          AND prior.batch-1=baseline AND prior.reason=why AND prior.schedule=entries
          THEN RETURN prior.batch; END IF;
        RAISE EXCEPTION 'Publication key conflict';
    END IF;
    IF baseline IS DISTINCT FROM scope.current_batch OR jsonb_typeof(entries) IS DISTINCT FROM 'array'
      OR jsonb_array_length(entries)>64 OR octet_length(entries::text)>262144
      THEN RAISE EXCEPTION 'Invalid baseline or schedule'; END IF;

    FOR item IN SELECT value FROM jsonb_array_elements(entries) LOOP
        IF jsonb_typeof(item) <> 'object'
          OR NOT (item ?& ARRAY['start','end','document_id','review_digest','evidence'])
          OR item - ARRAY['start','end','document_id','review_digest','evidence'] <> '{}'::jsonb
          OR (item->>'start') IS NULL OR item->>'start' !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
          OR item->>'end' !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
          OR jsonb_typeof(item->'evidence') IS DISTINCT FROM 'array'
          OR jsonb_array_length(item->'evidence') NOT BETWEEN 1 AND 16
          THEN RAISE EXCEPTION 'Invalid policy term'; END IF;
        first_day := (item->>'start')::date;
        IF seen>0 AND first_day IS DISTINCT FROM last_day THEN
            RAISE EXCEPTION 'Overlapping or incomplete schedule';
        END IF;
        last_day := (item->>'end')::date;
        IF last_day<=first_day THEN RAISE EXCEPTION 'Empty business interval'; END IF;
        seen := seen+1;
        doc := (item->>'document_id')::uuid;
        PERFORM FROM public.documents d
          JOIN public.principals p ON p.id=d.principal_id
          JOIN public.ingestion_jobs j ON j.id=d.publication_job_id
          JOIN public.ingestion_sources s ON s.id=j.registration_id
          WHERE d.id=doc AND p.tenant_id=scope.tenant_id AND p.active
            AND d.status='ready' AND d.deleted_at IS NULL
            AND s.review_digest=item->>'review_digest' AND d.source=s.source
          FOR SHARE OF p,d;
        IF NOT FOUND THEN RAISE EXCEPTION 'Unapproved policy source'; END IF;
        ids := '{}';
        FOR proof IN SELECT value FROM jsonb_array_elements(item->'evidence') LOOP
            IF jsonb_typeof(proof)<>'object' OR proof - ARRAY['id','digest','page','chunk_index'] <> '{}'::jsonb
              OR (proof->>'id')::uuid=ANY(ids) THEN RAISE EXCEPTION 'Invalid evidence'; END IF;
            PERFORM FROM public.chunks c WHERE c.document_id=doc AND c.id=(proof->>'id')::uuid
              AND jsonb_build_object('page',c.page,'chunk_index',c.chunk_index) <@ proof
              AND length(btrim(c.content))>0 AND octet_length(c.content)<=8192
              AND encode(sha256(convert_to(c.content,'UTF8')),'hex')=proof->>'digest'
              FOR SHARE;
            IF NOT FOUND THEN RAISE EXCEPTION 'Missing evidence'; END IF;
            ids := array_append(ids,(proof->>'id')::uuid);
        END LOOP;
    END LOOP;
    INSERT INTO public.policy_batches(scope_id,batch,request_key,publisher,publisher_oid,reason,schedule)
      VALUES(target,baseline+1,token,session_user,publisher_id,why,entries);
    UPDATE public.policy_scopes SET current_batch=baseline+1 WHERE id=target;
    RETURN baseline+1;
END $$
"""

# Choose a single batch before checking the selected source. An inaccessible
# correction must not cause a search for the newest accessible older version.
_RESOLVE = """
CREATE FUNCTION public.resolve_policy(target uuid, business_day date, replay_batch bigint)
RETURNS TABLE(batch bigint, starts_on date, ends_before date, document_id uuid, evidence jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT b.batch,(item->>'start')::date,(item->>'end')::date,d.id,item->'evidence'
    FROM public.policy_scopes s
    JOIN public.principals reader ON reader.id=public.rag_actor() AND reader.tenant_id=s.tenant_id AND reader.active
    JOIN public.policy_batches b ON b.scope_id=s.id AND b.batch=coalesce(replay_batch,s.current_batch)
    CROSS JOIN LATERAL jsonb_array_elements(b.schedule) item
    JOIN public.documents d ON d.id=(item->>'document_id')::uuid
    JOIN public.principals owner ON owner.id=d.principal_id AND owner.tenant_id=s.tenant_id AND owner.active
    JOIN public.ingestion_jobs j ON j.id=d.publication_job_id
    JOIN public.ingestion_sources src ON src.id=j.registration_id AND src.source=d.source
    WHERE s.id=target AND NOT s.frozen AND d.deleted_at IS NULL AND d.status='ready'
      AND (replay_batch IS NULL OR EXISTS (
         SELECT FROM public.policy_auditors a WHERE a.scope_id=target AND a.principal_id=reader.id
      ))
      AND (owner.id=reader.id OR (current_setting('rag.department',true)='on'
           AND d.id IN (SELECT public.department_documents(reader.id))))
      AND src.review_digest=item->>'review_digest'
      AND (item->>'start')::date<=business_day
      AND (item->>'end' IS NULL OR business_day<(item->>'end')::date)
$$
"""


def downgrade() -> None:
    op.execute("LOCK TABLE public.policy_scopes IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS(SELECT FROM public.policy_scopes) THEN
            RAISE EXCEPTION 'Archive governed policy scopes before downgrade';
          END IF;
        END $$
    """)
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
    op.execute(
        "DROP TABLE public.policy_batches,public.policy_auditors,public.policy_publishers,public.policy_scopes"
    )
