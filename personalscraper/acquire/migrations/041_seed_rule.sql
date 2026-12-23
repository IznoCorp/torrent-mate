-- 041: the rule that meets a seed obligation, snapshotted on its row like its floors (rows 826, 832).
--
-- A tracker's economy may say an obligation is met by seed time only (``seed_time_only``): its ratio then frees
-- nothing. The choice is recorded at the row's writing, as ``min_seed_time_s`` and ``min_ratio`` are:
--   'time_or_ratio' — met by seed time, or by ratio (today's rule);
--   'time_only'     — met by seed time alone;
--   'unknown'       — the tracker's rules are not written (a cross-seed to a tracker with no economy block): nothing
--                     meets it, and the delete permit keeps the files it points at (operator ruling O-3 B).
-- NULL is « the rule was not recorded »: every row written before this migration. It is left untouched and read
-- through ONE resolver (``acquire.obligations.rule_of``): 'time_only' when its tracker's economy says so now, else
-- 'time_or_ratio' — the stricter reading of a row that holds no rule of its own, which can free nothing wrongly.
-- Additive, no backfill.

BEGIN TRANSACTION;

ALTER TABLE seed_obligation ADD COLUMN seed_rule TEXT
    CHECK (seed_rule IS NULL OR seed_rule IN ('time_or_ratio', 'time_only', 'unknown'));

INSERT OR IGNORE INTO schema_version(version) VALUES (41);
PRAGMA user_version = 41;

COMMIT;
