-- Splittable subtasks. An item with min_chunk_min set has its work split into sessions whose
-- number and lengths the solver picks, each between min_chunk_min and max_chunk_min. Without it,
-- max_chunk_min keeps its old meaning: the fewest near-equal sessions no longer than it (one
-- session when it is empty too).

ALTER TABLE items ADD COLUMN min_chunk_min integer;
ALTER TABLE items ADD CONSTRAINT items_split_bounds CHECK (
    min_chunk_min IS NULL
    OR (min_chunk_min > 0 AND max_chunk_min IS NOT NULL AND min_chunk_min <= max_chunk_min)
);

-- Subtasks already split by a longest session become splittable, with a 30m shortest session
-- (or the longest, if that is shorter).
UPDATE items SET min_chunk_min = LEAST(30, max_chunk_min)
 WHERE parent_id IS NOT NULL AND max_chunk_min IS NOT NULL AND NOT archived;
