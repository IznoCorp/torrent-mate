-- 068: a request keeps the instant it was asked.
--
-- `wanted.enqueued_at` is the cadence clock: a dead download switched for another release restarts it, and the
-- journey then said the title had been asked at the instant of the switch. `asked_at` holds the instant asked,
-- written at the first switch and nowhere else; NULL means `enqueued_at` still says it. Rows switched before this
-- script keep the date of their switch: the former one is written nowhere.

BEGIN TRANSACTION;

ALTER TABLE wanted ADD COLUMN asked_at INTEGER;

INSERT OR IGNORE INTO schema_version(version) VALUES (68);
PRAGMA user_version = 68;

COMMIT;
