-- 043: when the detect back-fill last tried a follow's original title or language (row 950).
--
-- The back-fill heals at most 25 follows per pass, in id order. A follow whose provider call fails for
-- good (no answer, a 404) stayed NULL and was retaken at every pass, so 25 such rows would have held every
-- row behind them out for ever. The back-fill now takes the follows it never tried first, then the one
-- tried longest ago, and stamps each attempt, answered or failed: ``original_backfill_attempted_at``, Unix
-- epoch seconds, NULL until the first attempt.
--
-- Additive, no backfill: every follow starts never tried.

BEGIN TRANSACTION;

ALTER TABLE followed_series ADD COLUMN original_backfill_attempted_at INTEGER;

INSERT OR IGNORE INTO schema_version(version) VALUES (43);
PRAGMA user_version = 43;

COMMIT;
