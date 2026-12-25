-- 029: a tunnel closes on the triage's two reasons (row 866).
--
-- A torrent the instance's own triage leaves alone for good (``triage_skip_reason``: kept for seeding only, or
-- no longer this instance's) blocked its tunnel on a step error nothing lifts. Its ingest now closes the tunnel
-- ``kept_for_seeding`` or ``not_own``. ``tunnel.closure_reason`` carries a CHECK listing the closures; SQLite
-- cannot change a CHECK in place, so the table is rebuilt with the two values added, every column copied by
-- name, every row kept as it is. Nothing else changes: same columns in the same order, same other CHECKs.
--
-- ``PRAGMA foreign_keys = OFF`` around the transaction, as acquire's 038 did: ``closure_seen``, ``filed_release``,
-- ``filed_release_history``, ``tunnel_block`` and ``tunnel_rung`` reference ``tunnel`` by name and are untouched
-- (with the keys on, dropping ``tunnel`` would cascade their rows away). The three indexes of ``tunnel`` go with
-- the old table and are created again as the baseline has them. One transaction: a failing statement leaves
-- the store at 28, unchanged (and ``apply_migrations`` restores its snapshot).

PRAGMA foreign_keys = OFF;

BEGIN TRANSACTION;

CREATE TABLE tunnel_new (
    id                 TEXT PRIMARY KEY,
    info_hash          TEXT,
    wanted_id          INTEGER,
    followed_id        INTEGER,
    media_key          TEXT,
    kind               TEXT CHECK (kind IN ('movie', 'episode', 'season')),
    season             INTEGER,
    episode            INTEGER,
    release_name       TEXT,
    chosen_at          INTEGER,
    staging_path       TEXT,
    rung               TEXT CHECK (rung IN (
        'ingest', 'sort', 'clean', 'scrape', 'cleanup', 'enforce', 'verify', 'trailers', 'dispatch', 'plex'
    )),
    state              TEXT NOT NULL CHECK (state IN ('queued', 'running', 'blocked', 'closed', 'done')),
    block_reason       TEXT CHECK (block_reason IN (
        'ratio_below_threshold', 'insufficient_space', 'content_missing', 'library_full',
        'tracker_unreachable', 'provider_unreachable', 'plex_unreachable', 'client_unreachable',
        'identity_pending', 'plex_match', 'step_error'
    )),
    resumes            TEXT CHECK (resumes IN ('auto', 'hand')),
    blocked_since      INTEGER,
    block_details_json TEXT,
    failed_step        TEXT CHECK (failed_step IN (
        'ingest', 'sort', 'clean', 'scrape', 'cleanup', 'enforce', 'verify', 'trailers', 'dispatch', 'plex'
    )),
    closure_reason     TEXT CHECK (closure_reason IN (
        'torrent_removed', 'files_absent', 'superseded', 'kept_for_seeding', 'not_own'
    )),
    closed_at          INTEGER,
    closure_winner     TEXT,
    created_at         INTEGER NOT NULL,
    updated_at         INTEGER NOT NULL,
    folder_left_at INTEGER,
    filed_path TEXT,
    folder_taken_by TEXT,
    carried_json TEXT
);

INSERT INTO tunnel_new (
    id, info_hash, wanted_id, followed_id, media_key, kind, season, episode, release_name, chosen_at,
    staging_path, rung, state, block_reason, resumes, blocked_since, block_details_json, failed_step,
    closure_reason, closed_at, closure_winner, created_at, updated_at, folder_left_at, filed_path,
    folder_taken_by, carried_json
)
SELECT
    id, info_hash, wanted_id, followed_id, media_key, kind, season, episode, release_name, chosen_at,
    staging_path, rung, state, block_reason, resumes, blocked_since, block_details_json, failed_step,
    closure_reason, closed_at, closure_winner, created_at, updated_at, folder_left_at, filed_path,
    folder_taken_by, carried_json
FROM tunnel;

DROP TABLE tunnel;
ALTER TABLE tunnel_new RENAME TO tunnel;

CREATE UNIQUE INDEX tunnel_info_hash ON tunnel (info_hash) WHERE info_hash IS NOT NULL AND state != 'closed';

CREATE INDEX tunnel_state ON tunnel (state);

CREATE INDEX tunnel_wanted ON tunnel (wanted_id);

PRAGMA user_version = 29;

COMMIT;

PRAGMA foreign_key_check;

PRAGMA foreign_keys = ON;
