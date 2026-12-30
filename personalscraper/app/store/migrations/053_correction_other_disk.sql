-- 052: a correction that sends a file to a show on another disk.
--
-- ``root`` was the one root every move is relative to. A file that belongs to another show may go to another disk: the
-- old places stay relative to ``root``, the new ones to ``to_root``. Both are NULL for a correction on one disk.

BEGIN TRANSACTION;

ALTER TABLE episode_correction ADD COLUMN to_disk_id INTEGER;
ALTER TABLE episode_correction ADD COLUMN to_root TEXT;

PRAGMA user_version = 52;

COMMIT;
