-- 060: what « stop after this one » took out of a television's queue (JSON), so that it can be put back.

BEGIN TRANSACTION;

ALTER TABLE plex_device ADD COLUMN held_queue TEXT;

PRAGMA user_version = 60;

COMMIT;
