-- Deleting an account that can't stop halfway (Milestone 11e). Delete account now commits the rows'
-- deletion and the deleted_users record first, then deletes the Supabase login; if that call fails, the
-- check-in job retries it every minute until it succeeds. login_deleted_at is empty while the login may
-- still be there. Rows already here finished under the old order (the login went first, in one step).

ALTER TABLE deleted_users ADD COLUMN login_deleted_at timestamptz;
UPDATE deleted_users SET login_deleted_at = deleted_at;

-- The API marks its own account's login deleted (own_rows is FOR ALL, so it covers the update).
GRANT UPDATE (login_deleted_at) ON deleted_users TO mycal_app;

-- The job finds every account still waiting and marks each one once its login is gone. It may only
-- update a row still waiting (USING), and only to mark it finished (WITH CHECK: without it, USING would
-- also be checked against the new row, so setting login_deleted_at would be refused).
GRANT SELECT, UPDATE (login_deleted_at) ON deleted_users TO mycal_job;
CREATE POLICY job_reads_deletions ON deleted_users FOR SELECT TO mycal_job USING (true);
CREATE POLICY job_finishes_deletions ON deleted_users FOR UPDATE TO mycal_job
    USING (login_deleted_at IS NULL) WITH CHECK (login_deleted_at IS NOT NULL);
