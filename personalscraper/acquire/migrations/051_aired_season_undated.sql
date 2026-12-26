-- 051: the seasons of a followed show the provider lists an undated episode of.
--
-- `aired_episode` keeps the episodes with a known air date alone: an episode announced with no date is
-- left out, so a season on a break (its second half listed, not dated) read as a season whose every
-- episode has aired. Detect minted a season wanted for it and the search pass escalated its starved
-- episodes to a season pack, when no pack can cover a season that is not over.
--
-- One row per (follow, season) with an undated episode, replaced with the catalogue by the same detect
-- pass. Additive: empty until the next detect pass reads each show.

BEGIN TRANSACTION;

CREATE TABLE aired_season_undated (
    followed_id INTEGER NOT NULL REFERENCES followed_series(id) ON DELETE CASCADE,
    season      INTEGER NOT NULL,
    PRIMARY KEY (followed_id, season)
);

INSERT OR IGNORE INTO schema_version(version) VALUES (51);
PRAGMA user_version = 51;

COMMIT;
