-- 072: a follow somebody keeps although nothing has come for two years (the operator, 2027-01-02).
--
-- Such a show is proposed to leave, in « À traiter », to each of its followers. « Garder » is for good, for that
-- account, until a new episode airs: the row holds the last air date it was answered on, and a later one makes it
-- say nothing.

BEGIN TRANSACTION;

CREATE TABLE long_wait_kept (
    followed_id INTEGER NOT NULL REFERENCES followed_series(id) ON DELETE CASCADE,
    account_id  TEXT    NOT NULL,
    last_aired  TEXT    NOT NULL,   -- ISO-8601, the show's last air date when it was kept
    kept_at     INTEGER NOT NULL,   -- unix epoch s
    PRIMARY KEY (followed_id, account_id)
);

INSERT OR IGNORE INTO schema_version(version) VALUES (72);

PRAGMA user_version = 72;

COMMIT;
