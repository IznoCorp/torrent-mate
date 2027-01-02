-- 073: an account may ask for every resolution (the operator, 2027-01-02).
--
-- The general profile now holds a minimum resolution, so a requester's NULL floor means « as the general profile ».
-- Asking for every resolution is a choice of its own, kept as 0: the CHECK of 037 refused it.
--
-- SQLite cannot change a CHECK in place: the table is rebuilt, its rows kept as they are. Nothing refers to it.

BEGIN TRANSACTION;

CREATE TABLE acquisition_requester_new (
    followed_id INTEGER NOT NULL REFERENCES followed_series(id) ON DELETE CASCADE,
    account_id  TEXT    NOT NULL,
    via         TEXT    NOT NULL CHECK (via IN ('follow', 'request')),
    floor       INTEGER CHECK (floor IN (0, 720, 1080, 2160)),   -- 0: every resolution; NULL: the general profile's
    paused      INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
    since       INTEGER NOT NULL,
    PRIMARY KEY (followed_id, account_id)
);

INSERT INTO acquisition_requester_new (followed_id, account_id, via, floor, paused, since)
SELECT followed_id, account_id, via, floor, paused, since FROM acquisition_requester;

DROP TABLE acquisition_requester;
ALTER TABLE acquisition_requester_new RENAME TO acquisition_requester;

INSERT OR IGNORE INTO schema_version(version) VALUES (73);

PRAGMA user_version = 73;

COMMIT;
