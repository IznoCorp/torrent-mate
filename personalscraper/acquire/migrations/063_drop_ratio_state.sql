-- 063: the table `ratio_state` goes.
--
-- Nothing reads nor writes it any more: a tracker's ratio is what its last account reading says
-- (`tracker_observation`). Its rows are not carried: the figures they held are older than those readings, and each
-- poll reads the account again. The seeding obligations and the trackers' readings are untouched.
--
-- The switchover reads v0's own base, at v0's schema, where the table stands: it is not concerned.

BEGIN TRANSACTION;

DROP TABLE ratio_state;

INSERT OR IGNORE INTO schema_version(version) VALUES (63);
PRAGMA user_version = 63;

COMMIT;
