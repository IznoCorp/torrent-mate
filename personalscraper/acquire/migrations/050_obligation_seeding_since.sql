-- 050: an obligation keeps the instant its torrent's seeding is counted from.
--
-- The date an obligation is met by seed time was computed again at each hourly sweep, from that sweep's
-- instant and the client's seed counter. The counter of an idle torrent does not run with the wall clock:
-- the date said « known », to the minute, moved at each sweep (preprod reading, 2026-12-26), and the
-- deletion's refusal named another one, the row's writing plus its seed time.
--
-- `seeding_since` is written ONCE, by the first sweep that reads the torrent seeding: that sweep's instant
-- minus the seed time it read. The one deadline every reader serves is `seeding_since` plus the binding
-- seed time. A sweep writes it again only when that deadline has passed with the row still unmet: the
-- torrent did not seed without a break, and a date gone by would be said of an obligation still owed.
--
-- Additive: NULL on every existing row; the next sweep that reads its torrent seeding writes it.

BEGIN TRANSACTION;

ALTER TABLE seed_obligation ADD COLUMN seeding_since INTEGER;

INSERT OR IGNORE INTO schema_version(version) VALUES (50);
PRAGMA user_version = 50;

COMMIT;
