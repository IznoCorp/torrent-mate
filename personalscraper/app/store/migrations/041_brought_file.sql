-- 041: what a release brought beside its video, and where.
--
-- A release's screenshots, its cover, its text files and links were filed with the film, and Plex showed the release's
-- cover as the film's poster. Neither a name nor a content tells a release's file from one a person put in the folder:
-- a person may copy the release's own cover under a name Plex reads. So the ingest records the file itself, as it lands
-- in the staging: its release, its place in it, its content, and its identity on the disk, which a rename of its folder
-- keeps and a copy never has.

BEGIN TRANSACTION;

CREATE TABLE brought_file (
    release    TEXT NOT NULL,                    -- the release's folder, as it was ingested or extracted
    relative   TEXT NOT NULL,                    -- the file's path in it
    sha256     TEXT NOT NULL,
    mark       TEXT NOT NULL,                    -- « inode:size:mtime_ns » of the staged file
    brought_at REAL NOT NULL,
    PRIMARY KEY (release, relative, mark)
) WITHOUT ROWID;

CREATE INDEX idx_brought_file_mark ON brought_file(mark);

PRAGMA user_version = 41;

COMMIT;
