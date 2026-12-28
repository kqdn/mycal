-- Users (Milestone 11d). Every row belongs to a user. The API sets the user per transaction with
-- set_config('app.user_id', <id>, true) and app_user() reads it; a missing setting is NULL, which
-- matches no rows. New rows take their user_id from app_user() by default. Rows that existed
-- before this migration belong to a placeholder owner, the nil UUID, until claimed
-- (scripts/claim_data.py).

CREATE FUNCTION app_user() RETURNS uuid LANGUAGE sql STABLE AS $$
    SELECT nullif(current_setting('app.user_id', true), '')::uuid
$$;

-- The owner column, on every table holding a user's data.
ALTER TABLE settings ADD COLUMN user_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE series ADD COLUMN user_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE items ADD COLUMN user_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE item_deps ADD COLUMN user_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE blocks ADD COLUMN user_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE work_frames ADD COLUMN user_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE constraints ADD COLUMN user_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE planned_weeks ADD COLUMN user_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE shortfall_acks ADD COLUMN user_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE state ADD COLUMN user_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE proposal ADD COLUMN user_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000';

ALTER TABLE settings ALTER COLUMN user_id SET DEFAULT app_user();
ALTER TABLE series ALTER COLUMN user_id SET DEFAULT app_user();
ALTER TABLE items ALTER COLUMN user_id SET DEFAULT app_user();
ALTER TABLE item_deps ALTER COLUMN user_id SET DEFAULT app_user();
ALTER TABLE blocks ALTER COLUMN user_id SET DEFAULT app_user();
ALTER TABLE work_frames ALTER COLUMN user_id SET DEFAULT app_user();
ALTER TABLE constraints ALTER COLUMN user_id SET DEFAULT app_user();
ALTER TABLE planned_weeks ALTER COLUMN user_id SET DEFAULT app_user();
ALTER TABLE shortfall_acks ALTER COLUMN user_id SET DEFAULT app_user();
ALTER TABLE state ALTER COLUMN user_id SET DEFAULT app_user();
ALTER TABLE proposal ALTER COLUMN user_id SET DEFAULT app_user();

-- Keys that name a week, a setting or a single row become per user.
ALTER TABLE settings DROP CONSTRAINT settings_pkey, ADD PRIMARY KEY (user_id, key);
ALTER TABLE planned_weeks DROP CONSTRAINT planned_weeks_pkey, ADD PRIMARY KEY (user_id, week_start);
ALTER TABLE state DROP CONSTRAINT state_pkey, DROP CONSTRAINT state_id_check, DROP COLUMN id, ADD PRIMARY KEY (user_id);
ALTER TABLE proposal DROP CONSTRAINT proposal_pkey, DROP CONSTRAINT proposal_id_check, DROP COLUMN id, ADD PRIMARY KEY (user_id);
ALTER TABLE items DROP CONSTRAINT items_series_id_occurrence_date_key,
    ADD CONSTRAINT items_one_occurrence_per_date UNIQUE (user_id, series_id, occurrence_date);

-- Links between rows include the owner, so a row can never point at another user's row (foreign
-- key checks don't go through row-level security), and a user's rows move together when their
-- owner changes (ON UPDATE CASCADE, for claiming the placeholder's rows).
ALTER TABLE items ADD CONSTRAINT items_user_id_id_key UNIQUE (user_id, id);
ALTER TABLE items DROP CONSTRAINT items_parent_id_fkey,
    ADD CONSTRAINT items_parent_fkey FOREIGN KEY (user_id, parent_id) REFERENCES items (user_id, id)
        ON DELETE CASCADE ON UPDATE CASCADE DEFERRABLE;
ALTER TABLE item_deps DROP CONSTRAINT item_deps_item_id_fkey, DROP CONSTRAINT item_deps_depends_on_fkey,
    ADD CONSTRAINT item_deps_item_fkey FOREIGN KEY (user_id, item_id) REFERENCES items (user_id, id)
        ON DELETE CASCADE ON UPDATE CASCADE DEFERRABLE,
    ADD CONSTRAINT item_deps_depends_on_fkey FOREIGN KEY (user_id, depends_on) REFERENCES items (user_id, id)
        ON DELETE CASCADE ON UPDATE CASCADE DEFERRABLE;
ALTER TABLE blocks DROP CONSTRAINT blocks_item_id_fkey,
    ADD CONSTRAINT blocks_item_fkey FOREIGN KEY (user_id, item_id) REFERENCES items (user_id, id)
        ON DELETE CASCADE ON UPDATE CASCADE DEFERRABLE;
ALTER TABLE shortfall_acks DROP CONSTRAINT shortfall_acks_item_id_fkey,
    ADD CONSTRAINT shortfall_acks_item_fkey FOREIGN KEY (user_id, item_id) REFERENCES items (user_id, id)
        ON DELETE CASCADE ON UPDATE CASCADE DEFERRABLE;

DROP INDEX blocks_by_start;
CREATE INDEX blocks_by_user_start ON blocks (user_id, start);
CREATE INDEX series_by_user ON series (user_id);
CREATE INDEX work_frames_by_user ON work_frames (user_id);
CREATE INDEX constraints_by_user ON constraints (user_id);

-- The data version is per user: a write bumps its row's owner's version (both owners when a
-- row moves). A user without a state row has no version to bump yet.
CREATE OR REPLACE FUNCTION bump_data_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        UPDATE state SET data_version = data_version + 1 WHERE user_id = OLD.user_id;
    END IF;
    IF TG_OP = 'INSERT' OR (TG_OP = 'UPDATE' AND NEW.user_id IS DISTINCT FROM OLD.user_id) THEN
        UPDATE state SET data_version = data_version + 1 WHERE user_id = NEW.user_id;
    END IF;
    RETURN NULL;
END
$$;

-- Accounts deleted (DELETE /api/account), so a token issued before the deletion can't set the
-- account up again while it is still valid.
CREATE TABLE deleted_users (
    user_id uuid PRIMARY KEY,
    deleted_at timestamptz NOT NULL DEFAULT now()
);
