-- 071: suggestions drawn from what was watched (2027-01-02).
--
-- The cards a watched title brings are kept apart from the deck, under that title: a reader is served them only when
-- their own viewing holds it, computed at the read, so that no row here says who watched anything. `viewed_seed` is
-- when each watched title was last asked of the recommenders, a rotation of its own beside `suggestion_seed`;
-- `viewed_waiting` the titles a refused source alone left unanswered, taken after all the others.

BEGIN TRANSACTION;

CREATE TABLE viewed_seed (
    seed_key TEXT    PRIMARY KEY,
    asked_at INTEGER NOT NULL
);

CREATE TABLE viewed_waiting (
    seed_key TEXT    PRIMARY KEY,
    tried_at INTEGER NOT NULL
);

CREATE TABLE viewed_suggestion (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    seed_key     TEXT    NOT NULL,
    provider     TEXT    NOT NULL,
    provider_id  TEXT    NOT NULL,
    kind         TEXT    NOT NULL CHECK (kind IN ('movie', 'show')),
    title        TEXT    NOT NULL,
    year         INTEGER,
    rating       REAL,
    poster       TEXT,
    refreshed_at INTEGER NOT NULL,
    external_ids TEXT    NOT NULL DEFAULT '{}',
    details_at   INTEGER,
    UNIQUE (seed_key, provider, provider_id, kind)
);

INSERT OR IGNORE INTO schema_version(version) VALUES (71);

PRAGMA user_version = 71;

COMMIT;
