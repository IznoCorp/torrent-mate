-- 037: the episode files renamed as the episode they are, with what an undo puts back.
--
-- A row is written before the first rename and dropped once every file is back, once a person closed it, or thirty days
-- after a whole correction. It keeps what was asked, never where the files are: that is read on the disk each time.
-- ``done_at`` is NULL until the correction is whole; ``undo_begun_at`` is set from before the first rename of an undo
-- until it is whole, or wholly taken back.

BEGIN TRANSACTION;

CREATE TABLE episode_correction (
    id            INTEGER PRIMARY KEY,
    corrected_by  TEXT NOT NULL,
    title         TEXT NOT NULL,
    disk_id       INTEGER NOT NULL,              -- ``library.db``'s disk
    root          TEXT NOT NULL,                 -- the disk's root the moves are relative to
    moves         TEXT NOT NULL,                 -- JSON: [[old, new], ...], the video first
    size_bytes    INTEGER NOT NULL,              -- the video's, read on the disk under the locks, right before its rename
    mtime_ns      INTEGER NOT NULL,
    nfo_before    TEXT,                          -- NULL when the video had no NFO
    begun_at      REAL NOT NULL,
    done_at       REAL,
    undo_begun_at REAL,
    twins         TEXT NOT NULL                  -- JSON: [[place, size], ...], who else bore the former number then
);

PRAGMA user_version = 37;

COMMIT;
