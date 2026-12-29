-- 048: what left the disks and Plex may still list.
--
-- A deletion whose Plex trash was kept (a location of the section missing, a disk away) was logged and forgotten: the
-- medium stayed listed in Plex for good. Each folder deleted is a row from before Plex is told until Plex says it
-- lists nothing under it any more.

BEGIN TRANSACTION;

CREATE TABLE plex_gone (
    path      TEXT PRIMARY KEY,            -- what was deleted: a medium's folder, or one file of it
    gone_at   REAL NOT NULL,
    cause     TEXT,                        -- why Plex still lists it (app.library.plex_gone.PlexKeeps); NULL: not said
    attempts  INTEGER NOT NULL DEFAULT 0,  -- how many times Plex was told
    next_try  REAL NOT NULL                -- never none: it is told again until Plex lists it no more
) WITHOUT ROWID;

PRAGMA user_version = 48;

COMMIT;
