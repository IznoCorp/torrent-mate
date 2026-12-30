-- 062: ONE aired catalogue. `aired_episode`, `aired_season_undated` and `followed_series.series_status`
-- (the detection's own copy, per follow) are folded into `catalogue_show` / `catalogue_episode` and dropped.
--
-- A follow's key is its own numbering: its TVDB id, else its TMDB id (the order the detection polls in).
-- The result is the UNION of both lists. Where both say something of one episode or one status, the one read
-- LAST wins (the detection's when it read at or after the catalogue's last fetch), and what the winner does
-- not say the other keeps. What differed is kept in `catalogue_union_difference`, to be read with sqlite3:
--   only_detection / only_catalogue: an episode one list alone held;
--   air_date / status: both held it and said otherwise (season and episode NULL for a show's status).
--
-- Going back: restore `acquire.db.pre-migration-62.bak`, written beside the store before this script
-- (docs/reference/operations.md « The way back from one aired catalogue »).

BEGIN TRANSACTION;

ALTER TABLE catalogue_show ADD COLUMN undated_seasons TEXT NOT NULL DEFAULT '[]';
-- A shorter reading waiting for a second one: the aired episodes it lacked, and when it was made.
ALTER TABLE catalogue_show ADD COLUMN shorter_dropped TEXT;
ALTER TABLE catalogue_show ADD COLUMN shorter_at REAL;

UPDATE catalogue_show SET undated_seasons = (
    SELECT json_group_array(season) FROM (
        SELECT DISTINCT e.season FROM catalogue_episode e
        WHERE e.provider = catalogue_show.provider AND e.provider_id = catalogue_show.provider_id
          AND e.season >= 1 AND e.air_date IS NULL
        ORDER BY e.season
    )
);

CREATE TABLE catalogue_union_difference (
    provider    TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    season      INTEGER,
    episode     INTEGER,
    difference  TEXT NOT NULL
);

-- Each follow of a show, its key and when the detection last read it.
CREATE TEMP TABLE follow_key AS
SELECT f.id AS followed_id,
       CASE WHEN json_extract(f.media_ref_json, '$.tvdb_id') IS NOT NULL THEN 'tvdb' ELSE 'tmdb' END AS provider,
       CAST(COALESCE(json_extract(f.media_ref_json, '$.tvdb_id'), json_extract(f.media_ref_json, '$.tmdb_id'))
            AS TEXT) AS provider_id,
       f.series_status AS status,
       (SELECT MAX(a.updated_at) FROM aired_episode a WHERE a.followed_id = f.id) AS read_at
FROM followed_series f
WHERE f.kind = 'show'
  AND COALESCE(json_extract(f.media_ref_json, '$.tvdb_id'), json_extract(f.media_ref_json, '$.tmdb_id'))
      IS NOT NULL;

-- One line per show: its last reading, whether that is at least as fresh as the catalogue's, and its status
-- (the last read follow's, else any follow's).
CREATE TEMP TABLE detected_show AS
SELECT k.provider, k.provider_id, MAX(k.read_at) AS read_at,
       (SELECT s.status FROM follow_key s WHERE s.provider = k.provider AND s.provider_id = k.provider_id
          AND s.status IS NOT NULL ORDER BY s.read_at DESC, s.followed_id DESC LIMIT 1) AS status,
       COALESCE(MAX(k.read_at) >= COALESCE(
           (SELECT c.fetched_at FROM catalogue_show c
             WHERE c.provider = k.provider AND c.provider_id = k.provider_id), 0), 0) AS newer
FROM follow_key k
GROUP BY k.provider, k.provider_id;

-- One line per episode the detection holds, the last read follow's (SQLite takes the bare columns from the
-- MAX row); an empty date is no date.
CREATE TEMP TABLE detected_episode AS
SELECT k.provider, k.provider_id, a.season, a.episode, NULLIF(a.air_date, '') AS air_date, a.title,
       MAX(a.updated_at) AS read_at
FROM aired_episode a JOIN follow_key k ON k.followed_id = a.followed_id
GROUP BY k.provider, k.provider_id, a.season, a.episode;

INSERT INTO catalogue_union_difference
SELECT d.provider, d.provider_id, d.season, d.episode, 'only_detection'
FROM detected_episode d
WHERE EXISTS (SELECT 1 FROM catalogue_show c WHERE c.provider = d.provider AND c.provider_id = d.provider_id
                AND c.fetched_at IS NOT NULL)
  AND NOT EXISTS (SELECT 1 FROM catalogue_episode e WHERE e.provider = d.provider AND e.provider_id = d.provider_id
                    AND e.season = d.season AND e.episode = d.episode);

INSERT INTO catalogue_union_difference
SELECT e.provider, e.provider_id, e.season, e.episode, 'only_catalogue'
FROM catalogue_episode e JOIN detected_show s ON s.provider = e.provider AND s.provider_id = e.provider_id
WHERE s.read_at IS NOT NULL AND e.season >= 1 AND e.air_date IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM detected_episode d WHERE d.provider = e.provider AND d.provider_id = e.provider_id
                    AND d.season = e.season AND d.episode = e.episode);

INSERT INTO catalogue_union_difference
SELECT d.provider, d.provider_id, d.season, d.episode, 'air_date'
FROM detected_episode d
JOIN catalogue_episode e ON e.provider = d.provider AND e.provider_id = d.provider_id
                        AND e.season = d.season AND e.episode = d.episode
WHERE COALESCE(e.air_date, '') != COALESCE(d.air_date, '');

INSERT INTO catalogue_union_difference
SELECT s.provider, s.provider_id, NULL, NULL, 'status'
FROM detected_show s JOIN catalogue_show c ON c.provider = s.provider AND c.provider_id = s.provider_id
WHERE s.status IS NOT NULL AND c.status IS NOT NULL AND s.status != c.status;

UPDATE catalogue_episode SET
    air_date = (
        SELECT CASE WHEN s.newer THEN COALESCE(d.air_date, catalogue_episode.air_date)
                    ELSE COALESCE(catalogue_episode.air_date, d.air_date) END
        FROM detected_episode d JOIN detected_show s USING (provider, provider_id)
        WHERE d.provider = catalogue_episode.provider AND d.provider_id = catalogue_episode.provider_id
          AND d.season = catalogue_episode.season AND d.episode = catalogue_episode.episode),
    title = (
        SELECT CASE WHEN s.newer THEN COALESCE(d.title, catalogue_episode.title)
                    ELSE COALESCE(catalogue_episode.title, d.title) END
        FROM detected_episode d JOIN detected_show s USING (provider, provider_id)
        WHERE d.provider = catalogue_episode.provider AND d.provider_id = catalogue_episode.provider_id
          AND d.season = catalogue_episode.season AND d.episode = catalogue_episode.episode)
WHERE EXISTS (
    SELECT 1 FROM detected_episode d
    WHERE d.provider = catalogue_episode.provider AND d.provider_id = catalogue_episode.provider_id
      AND d.season = catalogue_episode.season AND d.episode = catalogue_episode.episode);

INSERT OR IGNORE INTO catalogue_episode (provider, provider_id, season, episode, air_date, title)
SELECT provider, provider_id, season, episode, air_date, title FROM detected_episode;

-- A show the catalogue never held: a status alone leaves it « never fetched ».
INSERT OR IGNORE INTO catalogue_show (provider, provider_id, status, fetched_at, last_attempt_at, failures)
SELECT provider, provider_id, status, read_at, COALESCE(read_at, 0), 0
FROM detected_show WHERE read_at IS NOT NULL OR status IS NOT NULL;

UPDATE catalogue_show SET
    status = (SELECT CASE WHEN s.newer THEN COALESCE(s.status, catalogue_show.status)
                          ELSE COALESCE(catalogue_show.status, s.status) END
              FROM detected_show s
              WHERE s.provider = catalogue_show.provider AND s.provider_id = catalogue_show.provider_id),
    -- The detection's seasons stand where its reading is the last; else both lists' are kept.
    undated_seasons = (
        SELECT json_group_array(season) FROM (
            SELECT u.season FROM aired_season_undated u JOIN follow_key k ON k.followed_id = u.followed_id
             WHERE k.provider = catalogue_show.provider AND k.provider_id = catalogue_show.provider_id
            UNION
            SELECT j.value FROM json_each(catalogue_show.undated_seasons) j
             WHERE NOT (SELECT s.newer FROM detected_show s
                        WHERE s.provider = catalogue_show.provider AND s.provider_id = catalogue_show.provider_id)
            ORDER BY 1
        )
    ),
    fetched_at = (SELECT CASE WHEN s.read_at IS NULL THEN catalogue_show.fetched_at
                              ELSE MAX(COALESCE(catalogue_show.fetched_at, 0), s.read_at) END
                  FROM detected_show s
                  WHERE s.provider = catalogue_show.provider AND s.provider_id = catalogue_show.provider_id),
    last_attempt_at = (SELECT MAX(catalogue_show.last_attempt_at, COALESCE(s.read_at, 0))
                       FROM detected_show s
                       WHERE s.provider = catalogue_show.provider AND s.provider_id = catalogue_show.provider_id)
WHERE EXISTS (SELECT 1 FROM detected_show s
              WHERE s.provider = catalogue_show.provider AND s.provider_id = catalogue_show.provider_id);

DROP TABLE follow_key;
DROP TABLE detected_show;
DROP TABLE detected_episode;
DROP TABLE aired_episode;
DROP TABLE aired_season_undated;
ALTER TABLE followed_series DROP COLUMN series_status;

INSERT OR IGNORE INTO schema_version(version) VALUES (62);
PRAGMA user_version = 62;

COMMIT;
