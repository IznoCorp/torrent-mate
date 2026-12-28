-- 035: the episodes the provider's catalogue does not know, once a person answered them.
--
-- Two answers. « It is right »: the file is well named and the catalogue does not list it, so the queue never asks
-- again. The row is keyed by the show's provider id and the numbers, never by an index row, which a rebuild of the
-- index renumbers. « It is another episode »: the file and its companions were renamed; the row keeps where each of
-- them was and what the NFO said, so that the correction can be undone. ``done_at`` is NULL from the moment the
-- renames begin until they are whole: such a row whose act is over is one the process stopped in the middle of.
-- ``undo_begun_at`` says the same of its undo, from before its first rename until ``undone_at``.

BEGIN TRANSACTION;

CREATE TABLE off_catalogue_accepted (
    provider     TEXT NOT NULL,
    provider_id  TEXT NOT NULL,
    season       INTEGER NOT NULL,
    episode      INTEGER NOT NULL,
    last_episode INTEGER NOT NULL,
    accepted_at  REAL NOT NULL,
    accepted_by  TEXT NOT NULL,
    PRIMARY KEY (provider, provider_id, season, episode, last_episode)
);

CREATE TABLE episode_correction (
    id           INTEGER PRIMARY KEY,
    corrected_by TEXT NOT NULL,
    title        TEXT NOT NULL,                 -- the show the file was filed under
    new_title    TEXT NOT NULL,                 -- the show it is filed under now
    disk_id      INTEGER NOT NULL,              -- ``library.db``'s disk
    root         TEXT NOT NULL,                 -- the disk's root the moves are relative to
    moves        TEXT NOT NULL,                 -- JSON: [[old, new], ...], the video first
    size_bytes   INTEGER NOT NULL,              -- the video's, so that an undo moves that very file
    mtime_ns     INTEGER NOT NULL,
    nfo_before   TEXT,                          -- NULL when the video had no NFO
    begun_at     REAL NOT NULL,
    done_at      REAL,
    undo_begun_at REAL,
    undone_at    REAL
);

PRAGMA user_version = 35;

COMMIT;
