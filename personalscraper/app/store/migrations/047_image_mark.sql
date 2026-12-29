-- 047: the retry of images: how each image was judged, and where a try that takes several passes stopped.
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

-- A show may lack hundreds of images: a try asks for a few, and the next pass goes on from there.
ALTER TABLE owed ADD COLUMN progress TEXT;

PRAGMA user_version = 47;

COMMIT;
