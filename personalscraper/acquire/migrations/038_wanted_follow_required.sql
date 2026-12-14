-- 038: every wanted row belongs to a follow (k9 P17b, K3, DESIGN § 2.6).
--
-- ``wanted.followed_id`` was ``REFERENCES followed_series(id) ON DELETE SET NULL``: removing a follow
-- (an acquired film, a follow taken off) left its closed rows with no follow, and the code carried a
-- « no follow » branch at every reader of the column. From here a follow is never deleted under its
-- rows: ``FollowRepository.delete`` marks it removed (``removed_at``, ``active = 0``) when a wanted row
-- is left, and the column is NOT NULL with a plain (``NO ACTION``) foreign key.
--
-- Step 1 settles the rows already orphaned, no row deleted:
--   * a row takes the follow that holds its medium (same ``media_ref_json``, same kind: a film is a
--     ``movie``, anything else a ``show``), the oldest when several do;
--   * a medium no follow holds gets one, soft-removed (``active = 0``, ``removed_at`` the newest
--     ``enqueued_at`` of its rows, ``added_at`` the oldest), so it reads as a follow taken off and
--     stays out of every pass. Its title is lost with the deleted follow: it names the first id the
--     rows carry (``tvdb 81189``, ``tmdb 603``, ``imdb tt0000001``).
-- Step 2 rebuilds ``wanted`` (SQLite cannot add NOT NULL in place) with ``PRAGMA foreign_keys = OFF``
-- around the transaction, as 013 did: ``wanted_candidate`` references ``wanted`` by name and is untouched.
--
-- This touches dev and preprod only: production runs v0, whose stores the reprise reads.

PRAGMA foreign_keys = OFF;

BEGIN TRANSACTION;

INSERT INTO followed_series (media_ref_json, title, active, added_at, kind, scope, removed_at)
SELECT w.media_ref_json,
       COALESCE(
           'tvdb ' || json_extract(w.media_ref_json, '$.tvdb_id'),
           'tmdb ' || json_extract(w.media_ref_json, '$.tmdb_id'),
           'imdb ' || json_extract(w.media_ref_json, '$.imdb_id'),
           'unknown'
       ),
       0,
       MIN(w.enqueued_at),
       CASE WHEN w.kind = 'movie' THEN 'movie' ELSE 'show' END,
       'follow',
       MAX(w.enqueued_at)
FROM wanted AS w
WHERE w.followed_id IS NULL
  AND NOT EXISTS (
      SELECT 1 FROM followed_series AS f
      WHERE f.media_ref_json = w.media_ref_json
        AND f.kind = CASE WHEN w.kind = 'movie' THEN 'movie' ELSE 'show' END
  )
GROUP BY w.media_ref_json, CASE WHEN w.kind = 'movie' THEN 'movie' ELSE 'show' END;

UPDATE wanted
SET followed_id = (
    SELECT MIN(f.id) FROM followed_series AS f
    WHERE f.media_ref_json = wanted.media_ref_json
      AND f.kind = CASE WHEN wanted.kind = 'movie' THEN 'movie' ELSE 'show' END
)
WHERE followed_id IS NULL;

CREATE TABLE wanted_new (
    id              INTEGER PRIMARY KEY,
    followed_id     INTEGER NOT NULL REFERENCES followed_series(id),
    media_ref_json  TEXT    NOT NULL,
    kind            TEXT    NOT NULL CHECK (kind IN ('movie', 'episode', 'season')),
    season          INTEGER,
    episode         INTEGER,
    status          TEXT    NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'searching', 'available',
                                      'grabbed', 'done', 'abandoned',
                                      'absorbed', 'fallback_episodes')),
    criteria_json   TEXT,
    enqueued_at     INTEGER NOT NULL,
    last_search_at  INTEGER,
    attempts        INTEGER NOT NULL DEFAULT 0,
    grabbed_hash    TEXT,
    last_search_outcome TEXT,
    last_search_found   INTEGER,
    tried_hashes_json TEXT,
    absorbed_by     INTEGER,
    last_search_best_json TEXT,
    last_grab_reason TEXT,
    last_grab_at INTEGER,
    trigger TEXT CHECK (trigger IN ('manual', 'automatic'))
);

INSERT INTO wanted_new (
    id, followed_id, media_ref_json, kind, season, episode, status, criteria_json, enqueued_at,
    last_search_at, attempts, grabbed_hash, last_search_outcome, last_search_found, tried_hashes_json,
    absorbed_by, last_search_best_json, last_grab_reason, last_grab_at, trigger
)
SELECT
    id, followed_id, media_ref_json, kind, season, episode, status, criteria_json, enqueued_at,
    last_search_at, attempts, grabbed_hash, last_search_outcome, last_search_found, tried_hashes_json,
    absorbed_by, last_search_best_json, last_grab_reason, last_grab_at, trigger
FROM wanted
ORDER BY id;

DROP TABLE wanted;
ALTER TABLE wanted_new RENAME TO wanted;

CREATE INDEX idx_wanted_pending
    ON wanted (status) WHERE status = 'pending';

INSERT OR IGNORE INTO schema_version(version) VALUES (38);
PRAGMA user_version = 38;

COMMIT;

PRAGMA foreign_key_check;

PRAGMA foreign_keys = ON;
