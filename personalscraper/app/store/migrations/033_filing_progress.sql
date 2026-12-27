-- 033: where the filing in progress stands, so that a screen reads it while it copies.
--
-- A film takes minutes to be copied onto its disk, a season an hour, and nothing said so: the pipeline
-- read as stuck. The dispatch that copies keeps here what it is doing, one row per dispatch, replaced as it
-- moves on and removed when it ends. ``owner`` is the tunnel's id, or ``run`` for a pipeline run, which files
-- its media one after the other and alone. A worker killed mid-copy leaves its row: a row is read only while
-- its owner is on the dispatch, and the next dispatch of that owner removes it first.

BEGIN TRANSACTION;

CREATE TABLE filing_progress (
    owner        TEXT PRIMARY KEY,
    item         TEXT NOT NULL,
    disk         TEXT NOT NULL,
    folder       TEXT NOT NULL,                 -- relative to the disk's root
    state        TEXT NOT NULL
                 CHECK (state IN ('waiting', 'resuming', 'copying', 'stalled', 'finishing')),
    since        REAL NOT NULL,                 -- since when it is in that state, epoch seconds
    arrived_at   REAL NOT NULL,                 -- when its destination was known: its rank at the disk
    bytes_done   INTEGER,                       -- NULL when the copy cannot say it
    bytes_total  INTEGER,
    eta_s        INTEGER,                       -- NULL while nothing founds it
    position     INTEGER,                       -- its rank in the run that files several
    queue_length INTEGER,
    updated_at   REAL NOT NULL
);

PRAGMA user_version = 33;

COMMIT;
