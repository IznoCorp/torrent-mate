-- 032: a cross-seed pair's own absence clock.
--
-- Additive: one nullable column on ``cross_seed_pair``, no row changed.
--   * ``absent_since``: when the sweep first did not find the entry of a running pair that has no open
--     obligation (unix epoch REAL seconds). An entry with an open obligation is timed by
--     ``seed_obligation.absent_since`` alone. NULL once the entry is seen again or the pair stops.
--
-- Wrapped in one transaction (008/009/024/025/026/027/028/029/030/031 pattern) so the DDL and the
-- user_version bump commit together.

BEGIN TRANSACTION;

ALTER TABLE cross_seed_pair ADD COLUMN absent_since REAL;

INSERT OR IGNORE INTO schema_version(version) VALUES (32);
PRAGMA user_version = 32;

COMMIT;
