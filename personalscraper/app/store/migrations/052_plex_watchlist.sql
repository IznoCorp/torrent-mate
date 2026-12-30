-- 052: each account's Plex watchlist, as it was last read.
--
-- The rows of one account are replaced whole at each reading that succeeds, and are read by that account's suggestions
-- alone. A reading only: nothing is written back to Plex. A row holds a title as the suggestions' deck does, so that
-- one rejection, one follow and one library answer serve both. They go with the account.

BEGIN TRANSACTION;

CREATE TABLE plex_watchlist (
    account_id    TEXT    NOT NULL REFERENCES account (id) ON DELETE CASCADE,
    position      INTEGER NOT NULL,              -- the account's order, the last added first
    provider      TEXT    NOT NULL,
    provider_id   TEXT    NOT NULL,
    kind          TEXT    NOT NULL CHECK (kind IN ('movie', 'show')),
    title         TEXT    NOT NULL,
    year          INTEGER,
    poster        TEXT,
    external_ids  TEXT    NOT NULL DEFAULT '{}', -- JSON
    details_at    INTEGER,                       -- when TMDB answered for the title and poster
    PRIMARY KEY (account_id, kind, provider, provider_id)
);

PRAGMA user_version = 52;

COMMIT;
