-- Each reclassification record names the medium it moves (K4b, DESIGN § 2.12).
--
-- A record held two paths and no medium, so a verb acting on a folder could only forget records by
-- path, and forgot those of another folder that had passed there. ``medium`` links one medium's
-- moves: a medium is where its latest move left it. ``id`` keeps the moves in the order they were
-- recorded (a ``rowid`` of its own may be renumbered). ``media_id`` becomes ``TEXT``: 014 declared
-- it ``INTEGER``, which read a ``mediaId`` of digits back as a number.
--
-- The table is rebuilt, no record lost. Each record 016 held becomes a medium of its own: its paths
-- do not say that two records are one medium's, and a record kept apart only keeps more. A
-- ``mediaId`` read as a whole number gets its sixteen digits back; one read as a floating number
-- (digits around one « e ») keeps that number's text. No read looks a record up by it.
--
-- No other table is touched. ``PRAGMA user_version`` inside the transaction.

BEGIN TRANSACTION;

CREATE TABLE reclassification_017 (
    id        INTEGER PRIMARY KEY,
    medium    TEXT NOT NULL,
    media_id  TEXT NOT NULL,
    from_path TEXT NOT NULL,
    to_path   TEXT NOT NULL,
    at        INTEGER NOT NULL
);

INSERT INTO reclassification_017 (medium, media_id, from_path, to_path, at)
SELECT
    lower(hex(randomblob(16))),
    CASE typeof(media_id) WHEN 'integer' THEN printf('%016d', media_id) ELSE CAST(media_id AS TEXT) END,
    from_path,
    to_path,
    at
FROM reclassification
ORDER BY at, rowid;

DROP TABLE reclassification;

ALTER TABLE reclassification_017 RENAME TO reclassification;

PRAGMA user_version = 17;

COMMIT;
