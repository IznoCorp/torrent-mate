-- 067: a follow rule may name an actor, and the exploration pages keep the last lists they read.
--
-- `follow_rule.criterion` is held by a CHECK, which SQLite changes only by rebuilding the table: a new table, every
-- row copied with its id, the old one dropped, the new one renamed. The foreign keys are off for the time of the
-- script, or dropping the old table would delete the matches and the requests with it; their references name
-- `follow_rule` and stand again once the new table takes that name. The AUTOINCREMENT high-water mark is carried
-- over, so a rule's id is never given twice. One transaction: interrupted anywhere, the table is as it was.
--
-- `explore_kept` is the last list read of each person or studio page, served with its date when TMDB does not answer.
-- Provider facts only, bounded in number, size and age by its writer.
--
-- 066 is another branch's number.

PRAGMA foreign_keys = OFF;

BEGIN TRANSACTION;

CREATE TABLE follow_rule_rebuilt (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      TEXT    NOT NULL,
    criterion       TEXT    NOT NULL
        CHECK (criterion IN ('studio', 'director', 'actor', 'collection', 'title', 'imdb')),
    value           TEXT    NOT NULL,
    label           TEXT    NOT NULL,
    kinds           TEXT    NOT NULL CHECK (kinds IN ('movie', 'show', 'both')),
    since_year      INTEGER,
    paused          INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
    auto_per_week   INTEGER CHECK (auto_per_week > 0),
    auto_since      INTEGER,
    created_at      INTEGER NOT NULL,
    tried_at        INTEGER,
    matched_at      INTEGER,
    failure         TEXT    CHECK (failure IN ('refused', 'unreachable', 'gone')),
    movie_total     INTEGER NOT NULL DEFAULT 0,
    movie_read      INTEGER NOT NULL DEFAULT 0,
    show_total      INTEGER NOT NULL DEFAULT 0,
    show_read       INTEGER NOT NULL DEFAULT 0,
    show_unread     INTEGER NOT NULL DEFAULT 0,
    deleted_at      INTEGER,
    CHECK ((auto_per_week IS NULL) = (auto_since IS NULL))
);

INSERT INTO follow_rule_rebuilt (
    id, account_id, criterion, value, label, kinds, since_year, paused, auto_per_week, auto_since, created_at,
    tried_at, matched_at, failure, movie_total, movie_read, show_total, show_read, show_unread, deleted_at
)
SELECT
    id, account_id, criterion, value, label, kinds, since_year, paused, auto_per_week, auto_since, created_at,
    tried_at, matched_at, failure, movie_total, movie_read, show_total, show_read, show_unread, deleted_at
FROM follow_rule;

DELETE FROM sqlite_sequence WHERE name = 'follow_rule_rebuilt';
INSERT INTO sqlite_sequence (name, seq)
SELECT 'follow_rule_rebuilt', seq FROM sqlite_sequence WHERE name = 'follow_rule';

DROP TABLE follow_rule;

ALTER TABLE follow_rule_rebuilt RENAME TO follow_rule;

CREATE UNIQUE INDEX ux_follow_rule_standing ON follow_rule (account_id, criterion, value) WHERE deleted_at IS NULL;

CREATE TABLE explore_kept (
    key     TEXT    PRIMARY KEY,
    read_at INTEGER NOT NULL,
    body    TEXT    NOT NULL
) WITHOUT ROWID;

CREATE INDEX ix_explore_kept_read_at ON explore_kept (read_at);

INSERT OR IGNORE INTO schema_version(version) VALUES (67);
PRAGMA user_version = 67;

COMMIT;

PRAGMA foreign_keys = ON;
