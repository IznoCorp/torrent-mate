-- When a closed tunnel's folder was seen gone from the staging (K4b, DESIGN § 2.8).
--
-- A tunnel closed ``superseded`` leaves its folder staged and holds it: no new tunnel is opened on
-- it. The hold ends with the folder: ``folder_left_at`` is set once the arrival watch sees it gone,
-- so a folder of that name staged later is a new medium. NULL while the folder is there. The row
-- keeps its ``staging_path``, which its closure's card reads.
--
-- Additive: one nullable column, no row touched. ``PRAGMA user_version`` inside the transaction.

BEGIN TRANSACTION;

ALTER TABLE tunnel ADD COLUMN folder_left_at INTEGER;

PRAGMA user_version = 16;

COMMIT;
