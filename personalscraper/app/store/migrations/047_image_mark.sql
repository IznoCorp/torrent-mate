-- 047: how each image of the library was judged, at the size and date it then had.
--
-- The daily look at what the filed media lack decoded every poster and landscape of every disk. An image whose size and
-- date did not move is what it was: it is no longer opened.

BEGIN TRANSACTION;

CREATE TABLE image_mark (
    path      TEXT PRIMARY KEY,
    size      INTEGER NOT NULL,
    mtime_ns  INTEGER NOT NULL,
    state     TEXT NOT NULL            -- « real », « stand_in » or « broken »
) WITHOUT ROWID;

PRAGMA user_version = 47;

COMMIT;
