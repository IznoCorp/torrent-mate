-- 051: the deletions of the library begun and not ended.
--
-- A process that died while it deleted a medium left its folder half empty and the library saying it whole, for good:
-- the journal's line of its intent was read by nobody. Each medium's deletion is a row from before its first file goes
-- until its index rows are gone; what is found here with nobody holding its folders was cut short, and is settled by
-- what the disks show (app.library.cut_short).

BEGIN TRANSACTION;

CREATE TABLE begun_deletion (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    begun_at  REAL NOT NULL,
    said      TEXT NOT NULL                -- JSON: the medium, who asked, its folders and the files each held
);

PRAGMA user_version = 51;

COMMIT;
