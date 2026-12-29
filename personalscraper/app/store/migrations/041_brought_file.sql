-- 041: what a release brought beside its video, by content.
--
-- A release's screenshots, its cover, its text files and links were filed with the film, and Plex showed the release's
-- cover as the film's poster. A name does not tell a release's file from one a person put in the folder: its content
-- does, recorded at the ingest, before anyone can reach the staged copy. Only what is recorded here is ever left out.

BEGIN TRANSACTION;

CREATE TABLE brought_file (
    sha256     TEXT PRIMARY KEY NOT NULL,
    brought_at REAL NOT NULL
) WITHOUT ROWID;

PRAGMA user_version = 41;

COMMIT;
