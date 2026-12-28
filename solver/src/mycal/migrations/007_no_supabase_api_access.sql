-- No access for anyone but our own roles (Milestone 11e). Supabase projects can grant its API roles
-- (anon, authenticated, service_role) everything on new tables, sequences and functions in public,
-- and Postgres grants EXECUTE on every new function to PUBLIC. The Data API is off and nothing of
-- ours uses those roles, so take it all away, now and for objects later migrations make.
-- `uv run mycal-migrate` then checks that only the owner, mycal_app and mycal_job have access.
--
-- Default privileges: Supabase grants its API roles per schema (FOR ROLE postgres IN SCHEMA public),
-- so those are revoked per schema. PUBLIC's EXECUTE on functions is a global default, and a
-- per-schema REVOKE can't remove a global default, so that one is revoked globally (in this
-- database only: default privileges are per database).
--
-- Locally the API roles and postgres don't exist, so only the PUBLIC parts do anything here.

DO $$
DECLARE
    api_role text;
    has_postgres boolean := EXISTS (SELECT FROM pg_roles WHERE rolname = 'postgres');
BEGIN
    FOREACH api_role IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = api_role) THEN
            EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', api_role);
            EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM %I', api_role);
            EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM %I', api_role);
            IF has_postgres THEN
                EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON TABLES FROM %I', api_role);
                EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON SEQUENCES FROM %I', api_role);
                EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM %I', api_role);
            END IF;
        END IF;
    END LOOP;
    IF has_postgres AND current_user <> 'postgres' THEN
        ALTER DEFAULT PRIVILEGES FOR ROLE postgres REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
    END IF;
END
$$;

-- Functions later migrations make, as the role running them (postgres on Supabase, the local owner here).
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
-- Policies and the user_id column defaults call app_user() as the role running the query.
GRANT EXECUTE ON FUNCTION app_user() TO mycal_app, mycal_job;
-- bump_data_version() runs as a trigger, which doesn't check EXECUTE; save_push_subscription() keeps
-- its grant to mycal_app from migration 004.
