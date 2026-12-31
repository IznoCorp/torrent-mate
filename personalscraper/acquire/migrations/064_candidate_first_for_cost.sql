-- 064: a stored candidate keeps why cost put it first.
--
-- With `acquire.prefer_low_ratio_cost` on, the search may put first a release the ranking alone would not have:
-- a free one, or one of a tracker whose account stands better (`acquire/cost_order.py`). The release picker says
-- so; it reads the stored set and asks no tracker, so the reason is kept with the set.
--
-- 'freeleech', 'tracker', or NULL: cost did not decide. Additive: NULL on every existing row.

BEGIN TRANSACTION;

ALTER TABLE wanted_candidate ADD COLUMN first_for_cost TEXT;

INSERT OR IGNORE INTO schema_version(version) VALUES (64);
PRAGMA user_version = 64;

COMMIT;
