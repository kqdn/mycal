-- The check-in job (Milestone 11e): every minute it notifies sessions that just ended and applies the
-- 4-hour rule, for every user, without anyone viewing a week.
--
-- It logs in as mycal_job, which can't bypass row-level security. Policies for that role alone let it
-- read the few things it needs across users: which checkable sessions ended (items, blocks), each
-- user's timezone (settings), and the push subscriptions, which it deletes when a push service says
-- they're gone. Everything per user (the 4-hour rule, re-planning, claiming a notification) runs after
-- SET LOCAL ROLE mycal_app with that user's id, under exactly the API's policies.
--
-- The role is created without a password: the local Postgres trusts local connections. A hosted
-- database sets one with ALTER ROLE mycal_job PASSWORD '...'.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mycal_job') THEN
        CREATE ROLE mycal_job LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END
$$;

GRANT mycal_app TO mycal_job;  -- SET LOCAL ROLE mycal_app for one user's work
GRANT USAGE ON SCHEMA public TO mycal_job;
GRANT SELECT ON schema_migrations TO mycal_job;  -- the startup check (store.check_schema)
GRANT SELECT ON items, blocks, settings TO mycal_job;
GRANT SELECT, DELETE ON push_subscriptions TO mycal_job;

CREATE POLICY job_reads ON items FOR SELECT TO mycal_job USING (true);
CREATE POLICY job_reads ON blocks FOR SELECT TO mycal_job USING (true);
CREATE POLICY job_reads ON settings FOR SELECT TO mycal_job USING (true);
CREATE POLICY job_reads ON push_subscriptions FOR SELECT TO mycal_job USING (true);
CREATE POLICY job_deletes ON push_subscriptions FOR DELETE TO mycal_job USING (true);

-- Which sessions were notified. Not a user table (snapshots and Accept never touch it, and it has no
-- data version trigger), and no foreign key to blocks: Accept puts blocks back, which would cascade
-- and let a session be notified twice. Claimed with INSERT ... ON CONFLICT DO NOTHING RETURNING, so
-- one transaction gets each session; old rows are cleared by the job.
CREATE TABLE check_in_notifications (
    user_id uuid NOT NULL,
    block_id uuid NOT NULL,
    notified_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, block_id)
);
CREATE INDEX check_in_notifications_age ON check_in_notifications (notified_at);

ALTER TABLE check_in_notifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE check_in_notifications FORCE ROW LEVEL SECURITY;
CREATE POLICY own_rows ON check_in_notifications USING (user_id = app_user()) WITH CHECK (user_id = app_user());
CREATE POLICY job_reads ON check_in_notifications FOR SELECT TO mycal_job USING (true);
CREATE POLICY job_clears ON check_in_notifications FOR DELETE TO mycal_job USING (true);
GRANT SELECT, INSERT, DELETE ON check_in_notifications TO mycal_app;
GRANT SELECT, DELETE ON check_in_notifications TO mycal_job;
