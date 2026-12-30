-- 060: why the engine asked a season whole.
--
-- `season_reason_json`: the episodes whose own searches found nothing to take, how many episodes the season has and
-- how many the library held, written by the search pass the instant it asks the season whole for them (a new row, or
-- one split into its episodes that it opens again). The season's card says it. Read back from the rows, the reason
-- was a guess: a season the detection asks absorbs episodes too, and one a person asked keeps their mark when the
-- engine opens it again.
--
-- Additive: NULL on every row there is, and on every season a person or the detection asks.

BEGIN TRANSACTION;

ALTER TABLE wanted ADD COLUMN season_reason_json TEXT;

INSERT OR IGNORE INTO schema_version(version) VALUES (60);
PRAGMA user_version = 60;

COMMIT;
