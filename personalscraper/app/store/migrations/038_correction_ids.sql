-- 038: a correction's id is given once.
--
-- The row goes at the undo or the closing, and SQLite gave its id to the next one: a page left open undid another
-- show's correction, or dropped its former NFO. ``AUTOINCREMENT`` never gives an id back; the count starts well past
-- those given before it, which nothing kept.

BEGIN TRANSACTION;

CREATE TABLE episode_correction_new (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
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

INSERT INTO episode_correction_new
    (id, corrected_by, title, disk_id, root, moves, size_bytes, mtime_ns, nfo_before, begun_at, done_at, undo_begun_at, twins)
SELECT id, corrected_by, title, disk_id, root, moves, size_bytes, mtime_ns, nfo_before, begun_at, done_at, undo_begun_at, twins
FROM episode_correction;

DROP TABLE episode_correction;
ALTER TABLE episode_correction_new RENAME TO episode_correction;

DELETE FROM sqlite_sequence WHERE name = 'episode_correction';
INSERT INTO sqlite_sequence (name, seq)
SELECT 'episode_correction', COALESCE(MAX(id), 0) + 100000 FROM episode_correction;

PRAGMA user_version = 38;

COMMIT;
