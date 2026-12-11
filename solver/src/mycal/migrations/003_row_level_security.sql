-- Row-level security (Milestone 11d). The API connects as mycal_app, a role that owns no table
-- and can't bypass row-level security, so the policies bind even if a query forgets its
-- user_id filter. FORCE makes them bind the tables' owner too (superusers still bypass them;
-- migrations and one-off scripts run as the owner). A missing app.user_id makes app_user()
-- NULL, which matches no rows.
--
-- The role is created without a password: the local Postgres trusts local connections. A hosted
-- database (Milestone 11e) sets one with ALTER ROLE mycal_app PASSWORD '...'.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mycal_app') THEN
        CREATE ROLE mycal_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO mycal_app;
GRANT SELECT, INSERT, UPDATE, DELETE
    ON settings, series, items, item_deps, blocks, work_frames, constraints, planned_weeks, shortfall_acks, state, proposal
    TO mycal_app;
GRANT SELECT, INSERT ON deleted_users TO mycal_app;
GRANT USAGE, SELECT, UPDATE ON SEQUENCE series_seq_seq, items_seq_seq, work_frames_seq_seq, constraints_seq_seq TO mycal_app;

ALTER TABLE settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE series ENABLE ROW LEVEL SECURITY;
ALTER TABLE items ENABLE ROW LEVEL SECURITY;
ALTER TABLE item_deps ENABLE ROW LEVEL SECURITY;
ALTER TABLE blocks ENABLE ROW LEVEL SECURITY;
ALTER TABLE work_frames ENABLE ROW LEVEL SECURITY;
ALTER TABLE constraints ENABLE ROW LEVEL SECURITY;
ALTER TABLE planned_weeks ENABLE ROW LEVEL SECURITY;
ALTER TABLE shortfall_acks ENABLE ROW LEVEL SECURITY;
ALTER TABLE state ENABLE ROW LEVEL SECURITY;
ALTER TABLE proposal ENABLE ROW LEVEL SECURITY;
ALTER TABLE deleted_users ENABLE ROW LEVEL SECURITY;

ALTER TABLE settings FORCE ROW LEVEL SECURITY;
ALTER TABLE series FORCE ROW LEVEL SECURITY;
ALTER TABLE items FORCE ROW LEVEL SECURITY;
ALTER TABLE item_deps FORCE ROW LEVEL SECURITY;
ALTER TABLE blocks FORCE ROW LEVEL SECURITY;
ALTER TABLE work_frames FORCE ROW LEVEL SECURITY;
ALTER TABLE constraints FORCE ROW LEVEL SECURITY;
ALTER TABLE planned_weeks FORCE ROW LEVEL SECURITY;
ALTER TABLE shortfall_acks FORCE ROW LEVEL SECURITY;
ALTER TABLE state FORCE ROW LEVEL SECURITY;
ALTER TABLE proposal FORCE ROW LEVEL SECURITY;
ALTER TABLE deleted_users FORCE ROW LEVEL SECURITY;

-- A user reads and writes only their own rows (USING for reads, updates and deletes; WITH CHECK
-- for the rows an insert or update leaves behind).
CREATE POLICY own_rows ON settings USING (user_id = app_user()) WITH CHECK (user_id = app_user());
CREATE POLICY own_rows ON series USING (user_id = app_user()) WITH CHECK (user_id = app_user());
CREATE POLICY own_rows ON items USING (user_id = app_user()) WITH CHECK (user_id = app_user());
CREATE POLICY own_rows ON item_deps USING (user_id = app_user()) WITH CHECK (user_id = app_user());
CREATE POLICY own_rows ON blocks USING (user_id = app_user()) WITH CHECK (user_id = app_user());
CREATE POLICY own_rows ON work_frames USING (user_id = app_user()) WITH CHECK (user_id = app_user());
CREATE POLICY own_rows ON constraints USING (user_id = app_user()) WITH CHECK (user_id = app_user());
CREATE POLICY own_rows ON planned_weeks USING (user_id = app_user()) WITH CHECK (user_id = app_user());
CREATE POLICY own_rows ON shortfall_acks USING (user_id = app_user()) WITH CHECK (user_id = app_user());
CREATE POLICY own_rows ON state USING (user_id = app_user()) WITH CHECK (user_id = app_user());
CREATE POLICY own_rows ON proposal USING (user_id = app_user()) WITH CHECK (user_id = app_user());
-- A request can see whether its own account was deleted, and record its own deletion.
CREATE POLICY own_rows ON deleted_users USING (user_id = app_user()) WITH CHECK (user_id = app_user());
