-- Run with psql as the isolated test database owner with superuser privileges.
-- Distinct session logins exercise SECURITY DEFINER and case-sensitive names.
\set ON_ERROR_STOP on
BEGIN;
CREATE ROLE "Test19Manager" LOGIN;
CREATE ROLE test19_reader LOGIN;
GRANT EXECUTE ON FUNCTION
    public.grant_department_read(uuid,uuid,timestamptz,timestamptz,text),
    public.revoke_department_read(uuid,text) TO "Test19Manager";
GRANT EXECUTE ON FUNCTION public.department_documents(uuid) TO test19_reader;

SELECT gen_random_uuid() AS tenant, gen_random_uuid() AS owner,
       gen_random_uuid() AS reader, gen_random_uuid() AS doc,
       gen_random_uuid() AS dept \gset
INSERT INTO principals VALUES (:'owner',:'tenant','auth19owner',true),
                              (:'reader',:'tenant','auth19reader',true);
INSERT INTO documents(id,owner_id,principal_id,source,status)
VALUES (:'doc','offline',:'owner','offline','ready');
INSERT INTO departments VALUES (:'dept',:'tenant');
INSERT INTO department_members VALUES (:'dept',:'tenant',:'reader');
INSERT INTO department_managers
SELECT :'dept',:'tenant',:'owner',rolname,oid
FROM pg_catalog.pg_roles WHERE rolname='Test19Manager';

SET LOCAL SESSION AUTHORIZATION "Test19Manager";
DO $$ BEGIN
    IF has_table_privilege('documents','select') OR
       has_table_privilege('department_grants','insert') THEN
        RAISE EXCEPTION 'manager has direct table access';
    END IF;
END $$;
SELECT grant_department_read(:'dept',:'doc',now(),now()+interval '1 hour','approved') AS granted \gset
RESET SESSION AUTHORIZATION;

SET LOCAL SESSION AUTHORIZATION test19_reader;
DO $$ BEGIN
    IF has_function_privilege('public.revoke_department_read(uuid,text)','execute') OR
       has_function_privilege('public.grant_department_read(uuid,uuid,timestamptz,timestamptz,text)','execute') OR
       has_table_privilege('department_grants','update') THEN
        RAISE EXCEPTION 'reader can manage grants';
    END IF;
END $$;
SELECT count(*)=1 AND bool_and(id=:'doc') AS visible FROM department_documents(:'reader') AS id \gset
\if :visible
\else
    DO $$ BEGIN RAISE EXCEPTION 'unexpected department visibility'; END $$;
\endif
RESET SESSION AUTHORIZATION;
SET LOCAL SESSION AUTHORIZATION "Test19Manager";
SELECT revoke_department_read(:'granted','withdrawn');
RESET SESSION AUTHORIZATION;
SET LOCAL SESSION AUTHORIZATION test19_reader;
SELECT count(*)=0 AS withdrawn FROM department_documents(:'reader') \gset
\if :withdrawn
\else
    DO $$ BEGIN RAISE EXCEPTION 'unexpected department visibility'; END $$;
\endif
ROLLBACK;
