-- The schema as of Milestone 11c: the 10 SQLite migrations folded into one, in Postgres types.
-- Moments are timestamptz, work-frame times are local `time` plus an IANA timezone,
-- params are jsonb with tagged values (see store.dump_json). Tables listed in the
-- order they were added get a `seq` column, which keeps that order (SQLite's rowid).
-- Foreign keys are DEFERRABLE so restoring a snapshot can insert rows in any order.

CREATE TABLE settings (
    key text PRIMARY KEY,
    value jsonb NOT NULL
);

CREATE TABLE series (
    id uuid PRIMARY KEY,
    seq bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    title text NOT NULL,
    rule jsonb NOT NULL,
    timezone text NOT NULL,
    start_date date NOT NULL,
    end_date date,
    skipped_dates jsonb NOT NULL,
    template jsonb NOT NULL,
    source text
);

CREATE TABLE items (
    id uuid PRIMARY KEY,
    seq bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    title text NOT NULL,
    flex_preset text NOT NULL,
    preset_params jsonb NOT NULL,
    checkable boolean NOT NULL,
    estimate_min integer,
    deadline timestamptz,
    parent_id uuid REFERENCES items (id) ON DELETE CASCADE DEFERRABLE,
    max_chunk_min integer,
    one_block_per_day boolean NOT NULL,
    keep_length boolean NOT NULL DEFAULT false,
    on_miss text NOT NULL,
    catch_up_of uuid,
    -- No foreign key: occurrences imported before series were stored point to series never saved.
    series_id uuid,
    occurrence_date date,
    source text,
    hand_edited boolean NOT NULL DEFAULT false,
    archived boolean NOT NULL DEFAULT false,
    UNIQUE (series_id, occurrence_date)
);
CREATE INDEX items_by_source ON items (source);
CREATE INDEX items_by_series ON items (series_id);
CREATE INDEX items_by_parent ON items (parent_id);

CREATE TABLE item_deps (
    item_id uuid NOT NULL REFERENCES items (id) ON DELETE CASCADE DEFERRABLE,
    depends_on uuid NOT NULL REFERENCES items (id) ON DELETE CASCADE DEFERRABLE,
    position integer NOT NULL,
    PRIMARY KEY (item_id, depends_on)
);
CREATE INDEX item_deps_by_depends_on ON item_deps (depends_on);

CREATE TABLE blocks (
    id uuid PRIMARY KEY,
    item_id uuid NOT NULL REFERENCES items (id) ON DELETE CASCADE DEFERRABLE,
    start timestamptz NOT NULL,
    "end" timestamptz NOT NULL,
    locked boolean NOT NULL,
    status text NOT NULL,
    completed_at timestamptz,
    actual_min integer,
    missed_action text
);
CREATE INDEX blocks_by_start ON blocks (start);
CREATE INDEX blocks_by_item ON blocks (item_id);

CREATE TABLE work_frames (
    id uuid PRIMARY KEY,
    seq bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    name text NOT NULL,
    weekdays integer[] NOT NULL,
    start_time time NOT NULL,
    end_time time NOT NULL,
    timezone text NOT NULL
);

CREATE TABLE constraints (
    id uuid PRIMARY KEY,
    seq bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    kind text NOT NULL,
    params jsonb NOT NULL,
    weight double precision NOT NULL,
    hard boolean NOT NULL,
    source text
);

-- Which weeks have a stored plan; feasible is false when nothing fit.
CREATE TABLE planned_weeks (
    week_start date PRIMARY KEY,
    feasible boolean NOT NULL,
    planned_at timestamptz NOT NULL
);

-- "N times a week" items whose fewer sessions were accepted, and how many that was.
CREATE TABLE shortfall_acks (
    item_id uuid PRIMARY KEY REFERENCES items (id) ON DELETE CASCADE DEFERRABLE,
    gets integer NOT NULL
);

-- State the API used to keep in its process (Milestone 11b): the data version and the one-time notice.
CREATE TABLE state (
    id integer PRIMARY KEY CHECK (id = 1),
    data_version bigint NOT NULL,
    notice text
);
INSERT INTO state (id, data_version) VALUES (1, 0);

-- The waiting proposal (Milestone 11b). snapshot is store.snapshot()'s JSON, kept as text.
CREATE TABLE proposal (
    id integer PRIMARY KEY CHECK (id = 1),
    summary text NOT NULL,
    left_over jsonb NOT NULL,
    weeks jsonb NOT NULL,
    blocks_before jsonb NOT NULL,
    snapshot text NOT NULL,
    base_version bigint NOT NULL
);

-- Every write to a user table bumps the data version, so no code path can forget to.
-- Row-level, so a statement that touches no rows leaves it alone (as SQLite's triggers did).
CREATE FUNCTION bump_data_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE state SET data_version = data_version + 1;
    RETURN NULL;
END
$$;

CREATE TRIGGER settings_bumps AFTER INSERT OR UPDATE OR DELETE ON settings FOR EACH ROW EXECUTE FUNCTION bump_data_version();
CREATE TRIGGER series_bumps AFTER INSERT OR UPDATE OR DELETE ON series FOR EACH ROW EXECUTE FUNCTION bump_data_version();
CREATE TRIGGER items_bumps AFTER INSERT OR UPDATE OR DELETE ON items FOR EACH ROW EXECUTE FUNCTION bump_data_version();
CREATE TRIGGER item_deps_bumps AFTER INSERT OR UPDATE OR DELETE ON item_deps FOR EACH ROW EXECUTE FUNCTION bump_data_version();
CREATE TRIGGER blocks_bumps AFTER INSERT OR UPDATE OR DELETE ON blocks FOR EACH ROW EXECUTE FUNCTION bump_data_version();
CREATE TRIGGER work_frames_bumps AFTER INSERT OR UPDATE OR DELETE ON work_frames FOR EACH ROW EXECUTE FUNCTION bump_data_version();
CREATE TRIGGER constraints_bumps AFTER INSERT OR UPDATE OR DELETE ON constraints FOR EACH ROW EXECUTE FUNCTION bump_data_version();
CREATE TRIGGER planned_weeks_bumps AFTER INSERT OR UPDATE OR DELETE ON planned_weeks FOR EACH ROW EXECUTE FUNCTION bump_data_version();
CREATE TRIGGER shortfall_acks_bumps AFTER INSERT OR UPDATE OR DELETE ON shortfall_acks FOR EACH ROW EXECUTE FUNCTION bump_data_version();
