-- 041: what a journey's files really hold.
--
-- A release was judged on its name alone: one named « FRENCH » without a French track was filed as a success. The
-- tracks and the frame of its files are read before the filing, and kept here: the card says them from this row, no
-- read of a file being made to draw a list.

BEGIN TRANSACTION;

ALTER TABLE tunnel ADD COLUMN tracks_read_json TEXT;

PRAGMA user_version = 41;

COMMIT;
