-- 074: when a request whose stored criteria cannot be read was last said in the log.
--
-- Such a row goes back to the queue at every pass, and each pass is a process of its own: only the store can
-- keep the log line to once an hour. Nothing else reads the column.

BEGIN TRANSACTION;

ALTER TABLE wanted ADD COLUMN unreadable_said_at INTEGER;

INSERT OR IGNORE INTO schema_version(version) VALUES (74);
PRAGMA user_version = 74;

COMMIT;
