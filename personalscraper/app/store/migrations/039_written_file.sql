-- 039: what the application wrote into a media folder, and for which medium.
--
-- A folder corrected into another medium must lose the sheets and images of the one it was first taken for, and those
-- alone: a file is the application's when its content is here, whatever its name or its place has become since. The
-- same image may serve several media, and a medium goes by one key per provider: hence one row per content and key.

BEGIN TRANSACTION;

CREATE TABLE written_file (
    sha256     TEXT NOT NULL,
    medium     TEXT NOT NULL,                    -- « movie:tmdb:603 », « tvshow:tvdb:403245 »
    written_at REAL NOT NULL,
    PRIMARY KEY (sha256, medium)
) WITHOUT ROWID;

PRAGMA user_version = 39;

COMMIT;
