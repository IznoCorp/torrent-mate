-- 052: a film's release date, and the episodes a person stopped waiting for.
--
-- A film not released yet said no date (row 813): ``followed_series`` kept the year alone, so its card read
-- « cherché, rien trouvé » and every pass searched the trackers for a film no tracker can hold. Three facts of
-- the provider's answer are kept on the follow's row:
--   ``release_date``       the film's release date, ISO-8601 (YYYY-MM-DD); NULL when the provider names none.
--   ``release_unreleased`` 1 when the provider says the film is not released yet (TMDB's status is anything
--                          but « Released »), 0 otherwise. With no date it is what tells « annoncé, date
--                          inconnue » from an old film whose date the provider never had.
--   ``release_read_at``    unix time of the provider's last answer; NULL while it was never asked or never
--                          answered. The follow reads it once, the detection reads it for the rows that were
--                          never read and again, a day apart, for a film still unreleased (a date moves).
-- A show's row keeps the three at their defaults: its dates are its episodes'.
--
-- ``episode_set_aside``: an episode (or a whole season: ``episode`` NULL) of a followed show a person stopped
-- waiting for (« Ne plus attendre cet épisode »). Closing its wanted row alone was undone by the next
-- detection, which reopens an abandoned row of a standing follow (the 12-12 ruling « only pausing or removing
-- a follow stops a request »): this mark is the person's word, read by the detection (no row written nor
-- reopened), by the season mint and conversion (no pack asked for a season holding a mark) and by the two
-- claims of the passes (a row of a marked episode is neither searched nor grabbed). « Reprendre » on the
-- follow panel's season row deletes the season's marks, and the next detection asks again what is missing.
-- A mark dies with its follow's row.
--
-- Additive, no backfill: every film reads « never read » until its next detection, and nothing is set aside.

BEGIN TRANSACTION;

ALTER TABLE followed_series ADD COLUMN release_date TEXT;
ALTER TABLE followed_series ADD COLUMN release_unreleased INTEGER NOT NULL DEFAULT 0
    CHECK (release_unreleased IN (0, 1));
ALTER TABLE followed_series ADD COLUMN release_read_at INTEGER;

CREATE TABLE episode_set_aside (
    followed_id  INTEGER NOT NULL REFERENCES followed_series(id) ON DELETE CASCADE,
    season       INTEGER NOT NULL,
    episode      INTEGER,            -- NULL: the whole season
    set_aside_at INTEGER NOT NULL,   -- unix epoch s
    account_id   TEXT                -- who asked; NULL when the account is not known
);

CREATE UNIQUE INDEX ux_episode_set_aside ON episode_set_aside (followed_id, season, COALESCE(episode, -1));

INSERT OR IGNORE INTO schema_version(version) VALUES (52);
PRAGMA user_version = 52;

COMMIT;
