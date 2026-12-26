-- 053: what each tracker account uploaded and downloaded, day by day, kept for good.
--
-- `tracker_observation` holds the hourly readings and the statistics poll prunes them after thirty days:
-- a day's volume, the difference between two of its counters, was lost with them. One row per
-- (tracker, day), the day being a calendar day in Europe/Paris, folded from the readings by each poll
-- before it prunes.
--
-- The counters are the tracker's own at the day's last reading. A delta is NULL when no pair of readings
-- could be attributed to the day: unknown, never 0. `from_start` says whether the day was measured from
-- its midnight on, `restarted` that a counter went down during it (its deltas then leave that step out).
--
-- Additive: empty until the next poll, which folds every reading still held.

BEGIN TRANSACTION;

CREATE TABLE tracker_day (
    tracker          TEXT    NOT NULL,
    day              TEXT    NOT NULL,
    first_at         INTEGER NOT NULL,
    last_at          INTEGER NOT NULL,
    uploaded_bytes   INTEGER NOT NULL,
    downloaded_bytes INTEGER NOT NULL,
    uploaded_delta   INTEGER,
    downloaded_delta INTEGER,
    from_start       INTEGER NOT NULL CHECK (from_start IN (0, 1)),
    restarted        INTEGER NOT NULL DEFAULT 0 CHECK (restarted IN (0, 1)),
    PRIMARY KEY (tracker, day)
);

INSERT OR IGNORE INTO schema_version(version) VALUES (53);
PRAGMA user_version = 53;

COMMIT;
