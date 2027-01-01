-- 069: a suggestion may be a title popular now, and an account may ask for others (2027-01-01).
--
-- The deck is completed with what is popular when the titles held or followed bring too few films or too few shows;
-- such a card is no title's recommendation and says so, with the reason ``popular_now``. The reason is held by a
-- CHECK, which SQLite changes only by rebuilding the table: a new table, every row copied with its id, the old one
-- dropped, the new one renamed. The AUTOINCREMENT high-water mark is carried over, so a card's id, which a cursor
-- holds, is never given twice. One transaction: interrupted anywhere, the table is as it was.

BEGIN TRANSACTION;

CREATE TABLE suggestion_rebuilt (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    provider     TEXT    NOT NULL,
    provider_id  TEXT    NOT NULL,
    kind         TEXT    NOT NULL CHECK (kind IN ('movie', 'show')),
    title        TEXT    NOT NULL,
    year         INTEGER,
    rating       REAL,
    poster       TEXT,
    reason       TEXT    NOT NULL CHECK (reason IN ('similar_to_owned', 'similar_to_followed', 'popular_now')),
    seed_key     TEXT    NOT NULL,
    refreshed_at INTEGER NOT NULL,
    external_ids TEXT    NOT NULL DEFAULT '{}',
    details_at   INTEGER,
    UNIQUE (provider, provider_id, kind)
);

INSERT INTO suggestion_rebuilt (
    id, provider, provider_id, kind, title, year, rating, poster, reason, seed_key, refreshed_at, external_ids,
    details_at
)
SELECT
    id, provider, provider_id, kind, title, year, rating, poster, reason, seed_key, refreshed_at, external_ids,
    details_at
FROM suggestion;

DELETE FROM sqlite_sequence WHERE name = 'suggestion_rebuilt';
INSERT INTO sqlite_sequence (name, seq)
SELECT 'suggestion_rebuilt', seq FROM sqlite_sequence WHERE name = 'suggestion';

DROP TABLE suggestion;

ALTER TABLE suggestion_rebuilt RENAME TO suggestion;

-- What each account has been shown and asked to see others than: the round of its gesture, the latest the highest.
-- Keyed by the title, not the card, so a mark outlives a rebuilt deck.
CREATE TABLE suggestion_seen (
    account_id  TEXT    NOT NULL,
    provider    TEXT    NOT NULL,
    provider_id TEXT    NOT NULL,
    kind        TEXT    NOT NULL CHECK (kind IN ('movie', 'show')),
    round       INTEGER NOT NULL,
    PRIMARY KEY (account_id, provider, provider_id, kind)
);

INSERT OR IGNORE INTO schema_version(version) VALUES (69);

PRAGMA user_version = 69;

COMMIT;
