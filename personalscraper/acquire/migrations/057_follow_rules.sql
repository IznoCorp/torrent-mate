-- 057: the follow rules, what each one matched, and what each one asked for.
--
-- A rule is an account's own (« every film of this studio », « of this director », of a collection, whose title
-- holds these words, or numbered by this IMDb id). Its matches are proposals: nothing is asked of them until the
-- account accepts one, or until the rule asks by itself for a future release, at most `auto_per_week` a week.
-- `auto_per_week` NULL (the default) never asks by itself; `auto_since` is when it was switched on, resumed or last
-- widened: a title released on that day or before is never asked automatically.
--
-- `movie_total` and `show_total` are the provider's counts, `movie_read` and `show_read` how many of them were read;
-- `show_unread` is how many shows the last read left out, their own record not read.
--
-- `follow_rule_match` holds what the provider gave: the facts of a title, never a state derived elsewhere. The state
-- a screen shows is read from the library, the follows and the account's rejections; `held_at` alone is kept, so a
-- title the library once held is never proposed again after a deletion. `seasons` is how many seasons of a show were
-- out when the rule last read them, `failed_at` when it last failed to ask for the title by itself and `auto_failure` why:
-- the titles not tried since come before it.
--
-- `follow_rule_request` outlives the rule: a deleted rule keeps its row (`deleted_at`) and its name, and what it
-- asked for still says which rule asked. `places` is what the title took of the week when it was asked for: one for a
-- film, one for each season out for a show.
--
-- Additive, no backfill.

BEGIN TRANSACTION;

CREATE TABLE follow_rule (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      TEXT    NOT NULL,
    criterion       TEXT    NOT NULL CHECK (criterion IN ('studio', 'director', 'collection', 'title', 'imdb')),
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

CREATE UNIQUE INDEX ux_follow_rule_standing ON follow_rule (account_id, criterion, value) WHERE deleted_at IS NULL;

CREATE TABLE follow_rule_match (
    rule_id      INTEGER NOT NULL REFERENCES follow_rule(id) ON DELETE CASCADE,
    kind         TEXT    NOT NULL CHECK (kind IN ('movie', 'show')),
    tmdb_id      INTEGER NOT NULL,
    tvdb_id      INTEGER,
    imdb_id      TEXT,
    title        TEXT    NOT NULL,
    original_title TEXT  NOT NULL DEFAULT '',
    release_date TEXT,
    poster       TEXT,
    episodes     INTEGER,
    seasons      INTEGER,
    popularity   REAL    NOT NULL DEFAULT 0,
    found_at     INTEGER NOT NULL,
    held_at      INTEGER,
    failed_at    INTEGER,
    auto_failure TEXT    CHECK (auto_failure IN ('no_tvdb_id', 'ids_unread', 'seasons_unread', 'request_failed')),
    PRIMARY KEY (rule_id, kind, tmdb_id)
) WITHOUT ROWID;

CREATE TABLE follow_rule_request (
    rule_id      INTEGER NOT NULL REFERENCES follow_rule(id) ON DELETE CASCADE,
    kind         TEXT    NOT NULL CHECK (kind IN ('movie', 'show')),
    tmdb_id      INTEGER NOT NULL,
    followed_id  INTEGER REFERENCES followed_series(id) ON DELETE SET NULL,
    automatic    INTEGER NOT NULL CHECK (automatic IN (0, 1)),
    requested_at INTEGER NOT NULL,
    places       INTEGER NOT NULL DEFAULT 1 CHECK (places > 0),
    PRIMARY KEY (rule_id, kind, tmdb_id)
) WITHOUT ROWID;

CREATE INDEX ix_follow_rule_request_followed ON follow_rule_request (followed_id);

INSERT OR IGNORE INTO schema_version(version) VALUES (57);
PRAGMA user_version = 57;

COMMIT;
