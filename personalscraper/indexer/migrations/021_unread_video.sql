-- 021: the videos whose tracks could not be read, and how many times it was tried.
--
-- A video no reader could open was stamped ``enriched_at`` with no ``media_stream`` row, and no pass ever took it
-- again. It is no longer stamped: each pass tries it anew, and this table bounds the tries. The row speaks of the
-- content it names (size and mtime): another content under the same row is tried from the start.

BEGIN TRANSACTION;

CREATE TABLE unread_video (
    file_id    INTEGER PRIMARY KEY REFERENCES media_file(id) ON DELETE CASCADE,
    size_bytes INTEGER NOT NULL,           -- the content tried, as media_file named it
    mtime_ns   INTEGER NOT NULL,
    tries      INTEGER NOT NULL,           -- how many passes failed to read it
    tried_at   INTEGER NOT NULL,           -- the last of them, epoch seconds
    cause      TEXT NOT NULL               -- why, as the reader said it
);

INSERT INTO schema_version (version) VALUES (21);
PRAGMA user_version = 21;

COMMIT;
