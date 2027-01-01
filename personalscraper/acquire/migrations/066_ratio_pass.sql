-- 066: RWK's passes and takes.
--
-- `ratio_pass` keeps the last passes of the ratio trial and downloads: `body` is the pass as the page reads it
-- (trackers, candidates, why nothing was taken), JSON, written by `app/trackers/ratio_pass.py` alone.
-- `ratio_take` keeps each torrent RWK added, for the daily batch of each tracker.
--
-- Additive: two new tables.

BEGIN TRANSACTION;

CREATE TABLE ratio_pass (
    run_uid    TEXT PRIMARY KEY,
    started_at INTEGER NOT NULL,
    body       TEXT NOT NULL
);

CREATE TABLE ratio_take (
    info_hash TEXT PRIMARY KEY,
    tracker   TEXT NOT NULL,
    taken_at  INTEGER NOT NULL
);

INSERT OR IGNORE INTO schema_version(version) VALUES (66);
PRAGMA user_version = 66;

COMMIT;
