-- 035: the episodes the provider's catalogue does not know that a person said are right.
--
-- The file is well named and the catalogue does not list it, so the queue never asks again. The row is keyed by the
-- show's provider id and the numbers, never by an index row, which a rebuild of the index renumbers.

BEGIN TRANSACTION;

CREATE TABLE off_catalogue_accepted (
    provider     TEXT NOT NULL,
    provider_id  TEXT NOT NULL,
    season       INTEGER NOT NULL,
    episode      INTEGER NOT NULL,
    last_episode INTEGER NOT NULL,
    accepted_at  REAL NOT NULL,
    accepted_by  TEXT NOT NULL,
    PRIMARY KEY (provider, provider_id, season, episode, last_episode)
);

PRAGMA user_version = 35;

COMMIT;
