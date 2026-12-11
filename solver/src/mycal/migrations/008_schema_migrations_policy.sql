-- schema_migrations under row-level security on purpose (Milestone 11e). Supabase's "Enable RLS on new
-- tables automatically" (the ensure_rls event trigger) turned it on when mycal-migrate created the table
-- there, with no policy, so mycal_app and mycal_job read no rows and the startup check (store.check_schema)
-- saw every migration as missing; the owner, which RLS doesn't bind unless forced, saw them all.
-- Turning it on here too keeps local and hosted alike, and the policy makes it readable either way.
-- Not forced: the owner writes it while migrating. It holds only migration names.

ALTER TABLE schema_migrations ENABLE ROW LEVEL SECURITY;

CREATE POLICY schema_versions_readable ON schema_migrations FOR SELECT TO mycal_app, mycal_job USING (true);
