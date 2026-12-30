-- 053: a correction that sends a file to a show on another disk.
--
-- ``root`` was the one root every move is relative to. A file that belongs to another show may go to another disk: the
-- old places stay relative to ``root``, the new ones to ``to_root``. Both are NULL for a correction on one disk.
--
-- ``made`` lists what a correction put in the folder it made for a show the library did not hold, each file with its
-- digest: only such a folder is taken back. NULL when the correction made none.

BEGIN TRANSACTION;

ALTER TABLE episode_correction ADD COLUMN to_disk_id INTEGER;
ALTER TABLE episode_correction ADD COLUMN to_root TEXT;
ALTER TABLE episode_correction ADD COLUMN made TEXT;

PRAGMA user_version = 53;

COMMIT;
