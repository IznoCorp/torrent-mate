-- 031: an account can be deleted, and what it asked for stays.
--
-- ``acquire.db`` holds who asked for a medium by the account's opaque key. The account gone, its key named
-- nobody: the cards would have shown it raw. This row keeps the name the interface says beside « compte
-- supprimé », and whether the role it held let it set a quality floor and a pause: what it had set on its own
-- asks stays in force, so a deletion never starts a follow it had paused nor lowers a quality it had asked.
-- No e-mail, no password, no link is kept.

BEGIN TRANSACTION;

CREATE TABLE removed_account (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    keeps_quality INTEGER NOT NULL CHECK (keeps_quality IN (0, 1)),
    keeps_pause   INTEGER NOT NULL CHECK (keeps_pause IN (0, 1)),
    removed_at    REAL NOT NULL
);

PRAGMA user_version = 31;

COMMIT;
