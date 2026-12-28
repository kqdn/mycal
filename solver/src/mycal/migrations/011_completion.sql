-- Completion per session, rolled up to the subtask (Part B). A subtask marked done (its Projects
-- circle, or its last session done) has completed_at set; its estimate stays as typed.
ALTER TABLE items ADD COLUMN completed_at timestamptz;

-- Time logged on an item outside any session ("Log time"): a done block kept as history, which
-- lowers the work left but isn't drawn or numbered as a session.
ALTER TABLE blocks ADD COLUMN logged boolean NOT NULL DEFAULT false;

-- A session checked off before its planned start, moved back to when it was likely done. Unchecking
-- it deletes it (the work goes back into planning), where unchecking one done at its own time puts
-- it back to waiting for its check-in.
ALTER TABLE blocks ADD COLUMN early boolean NOT NULL DEFAULT false;

-- The last check-off per user, for its Undo toast: the user's rows before it (as store.snapshot
-- writes them) and the data version after it. Undo restores them only while nothing else has
-- changed. Not a user table: never snapshotted, restored or copied. user_id as in 002, row-level
-- security and its policy as in 003.
CREATE TABLE undo_actions (
    user_id uuid PRIMARY KEY DEFAULT app_user(),
    summary text NOT NULL,
    snapshot text NOT NULL,
    data_version bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE undo_actions ENABLE ROW LEVEL SECURITY;
ALTER TABLE undo_actions FORCE ROW LEVEL SECURITY;
CREATE POLICY own_rows ON undo_actions USING (user_id = app_user()) WITH CHECK (user_id = app_user());
GRANT SELECT, INSERT, UPDATE, DELETE ON undo_actions TO mycal_app;

-- Subtasks whose sessions already hold all their work are done, as of their last session's answer.
UPDATE items i SET completed_at = d.last_done
  FROM (SELECT item_id, max(completed_at) AS last_done, sum(coalesce(actual_min, 0)) AS done_min
          FROM blocks WHERE status IN ('done', 'partial') GROUP BY item_id) d
 WHERE i.id = d.item_id AND i.parent_id IS NOT NULL AND i.estimate_min > 0 AND d.done_min >= i.estimate_min;
