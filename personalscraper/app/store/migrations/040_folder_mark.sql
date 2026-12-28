-- 040: what proves a staged folder is the one a journey was working on.
--
-- A step renames its medium's folder, then the journey is saved on the new name. A process killed between the two left
-- the journey on a name that no longer exists: relaunched, it closed as if its files had gone, its medium still in the
-- staging. The folder's identity on the disk is kept here while such a step runs, and cleared when it ends; found on a
-- journey at rest, it says its step was cut short, and tells its folder from any other.

BEGIN TRANSACTION;

ALTER TABLE tunnel ADD COLUMN folder_mark TEXT;

PRAGMA user_version = 40;

COMMIT;
