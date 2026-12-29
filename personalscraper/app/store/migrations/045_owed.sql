-- 045: what a filed medium still misses, and when it is tried again.
--
-- What a filing missed (a trailer refused, a title unread) was never asked for again once the medium was in the
-- library, and nobody was told. Each thing missing is a row, kept by the medium's provider id: a renamed folder keeps
-- it, a corrected or deleted medium loses it. A lane is what several media wait on together (YouTube): refused, it is
-- closed for all of them and none spends a try.

BEGIN TRANSACTION;

CREATE TABLE owed (
    medium        TEXT NOT NULL,               -- « movie:tmdb:603 », « tvshow:tvdb:403245 »
    kind          TEXT NOT NULL,               -- « trailer », « episode_titles », …
    since         REAL NOT NULL,
    backlog       INTEGER NOT NULL DEFAULT 0,  -- found in the library long after its filing: caught up slowly
    cause         TEXT,                        -- why the last try gave nothing; NULL before the first
    detail        TEXT,                        -- its last word, technical
    attempts      INTEGER NOT NULL DEFAULT 0,
    last_try      REAL,
    next_try      REAL,                        -- NULL: no try is left
    failing_since REAL,                        -- since when each try fails; NULL when nothing exists to be found
    PRIMARY KEY (medium, kind)
) WITHOUT ROWID;

CREATE TABLE owed_lane (
    lane          TEXT PRIMARY KEY,
    refused_since REAL NOT NULL,
    refusals      INTEGER NOT NULL,
    closed_until  REAL NOT NULL,
    detail        TEXT
) WITHOUT ROWID;

CREATE TABLE owed_look (
    kind          TEXT PRIMARY KEY,
    looked_at     REAL NOT NULL                -- when the whole library was last looked at for this kind
) WITHOUT ROWID;

PRAGMA user_version = 45;

COMMIT;
