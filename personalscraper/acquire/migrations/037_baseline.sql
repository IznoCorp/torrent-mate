-- acquire.db — the acquisition store's baseline, schema version 37 (k9 P17b).
--
-- It replaces the chain 001–037 (git keeps it; ``tests/fixtures/store_chains/acquire/`` holds a copy that
-- the schema-identity test runs against this script). The schema is the chain's head, object for object:
-- the same columns in the same order, the same CHECK constraints, the same indexes. 037 is the chain's
-- last ordinary migration (it dropped ``ux_followed_media_ref``), which the preprod's and dev's stores
-- took before this baseline replaced the chain, so a store at 37 continues with 038 and an empty one is
-- built by this script and then by 038.
--
-- A store that is neither empty nor at 37 is refused, never half-written (``core/sqlite/_migrate.py``):
-- v0's acquire store, at 24, is read by the reprise and never opened for migration.
--
-- ``schema_version`` holds the rows the chain left: one per script that wrote a marker, 014 none.

BEGIN TRANSACTION;

CREATE TABLE acquisition_requester (
    followed_id INTEGER NOT NULL REFERENCES followed_series(id) ON DELETE CASCADE,
    account_id  TEXT    NOT NULL,
    via         TEXT    NOT NULL CHECK (via IN ('follow', 'request')),
    floor       INTEGER CHECK (floor IN (720, 1080, 2160)),
    paused      INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
    since       INTEGER NOT NULL,
    PRIMARY KEY (followed_id, account_id)
);

CREATE TABLE aired_episode (
    followed_id INTEGER NOT NULL REFERENCES followed_series(id) ON DELETE CASCADE,
    season      INTEGER NOT NULL,
    episode     INTEGER NOT NULL,
    title       TEXT,
    air_date    TEXT    NOT NULL,   -- ISO-8601 date (YYYY-MM-DD)
    updated_at  INTEGER NOT NULL,   -- unix epoch s of the detect pass that wrote it
    PRIMARY KEY (followed_id, season, episode)
);

CREATE TABLE catalogue_episode (
    provider    TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    season      INTEGER NOT NULL,
    episode     INTEGER NOT NULL,
    air_date    TEXT,
    title       TEXT,
    PRIMARY KEY (provider, provider_id, season, episode)
);

CREATE TABLE catalogue_show (
    provider    TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    status      TEXT,
    fetched_at  REAL,
    last_attempt_at REAL NOT NULL,
    failures    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, provider_id)
);

CREATE TABLE cross_seed_clock (
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    last_search_at REAL    NOT NULL
);

CREATE TABLE cross_seed_exclusion (
    scope       TEXT NOT NULL CHECK (scope IN ('pair', 'title')),
    key         TEXT NOT NULL,
    tracker     TEXT NOT NULL,
    excluded_at REAL NOT NULL,
    PRIMARY KEY (scope, key, tracker)
);

CREATE TABLE cross_seed_history (
    source_hash TEXT NOT NULL,
    tracker     TEXT NOT NULL,
    searched_at REAL NOT NULL,  -- Unix timestamp (float) from time.time()
    PRIMARY KEY (source_hash, tracker)
);

CREATE TABLE cross_seed_pair (
    source_hash  TEXT NOT NULL,
    tracker      TEXT NOT NULL,
    state        TEXT CHECK (state IN ('active', 'stopped', 'error', 'noMatch')),
    reason       TEXT CHECK (reason IN (
        'piece_length_mismatch', 'file_list_mismatch', 'root_name_mismatch', 'v2_hybrid',
        'self_candidate', 'fetch_failed', 'verify_timeout', 'recheck_failed', 'magnet_not_supported',
        'parse_failed', 'inject_failed', 'obligation_write_failed', 'creation_failed', 'publish_failed'
    )),
    candidate    TEXT,
    via          TEXT CHECK (via IN ('search', 'upload')),
    at           REAL,
    stopped_at   REAL,
    stop_cause   TEXT CHECK (stop_cause IN ('switch', 'removed', 'gone')),
    entry_hash   TEXT,
    attempt_hash TEXT,
    attempt_at   REAL,
    absent_since REAL,
    tracker_reason TEXT,
    adopted      INTEGER NOT NULL DEFAULT 0,
    upload_issue TEXT CHECK (upload_issue IN (
        'medium_unidentified', 'kind_unsupported', 'category_unknown', 'language_unknown', 'quality_unknown',
        'audio_codec_unknown', 'archive_files', 'forbidden_source', 'banned_team', 'several_seasons',
        'file_too_large', 'upload_key_missing', 'tracker_unsupported', 'sheet_changed', 'rules_unread',
        'already_there', 'conditions_changed', 'interrupted', 'drafts_full', 'draft_there'
    )),
    PRIMARY KEY (source_hash, tracker)
);

CREATE TABLE cross_seed_publication (
    source_hash  TEXT NOT NULL,
    tracker      TEXT NOT NULL,
    state        TEXT NOT NULL CHECK (state IN (
        'prepared', 'sending', 'unanswered', 'refused', 'sent', 'listed', 'draft', 'draft_missing'
    )),
    info_hash    TEXT,
    site_hash    TEXT,
    site_id      TEXT,
    title        TEXT,
    sheet_digest TEXT NOT NULL,
    asked_by     TEXT NOT NULL,
    prepared_at  REAL NOT NULL,
    sent_at      REAL,
    answered_at  REAL,
    followed_at  REAL,
    act          TEXT NOT NULL DEFAULT 'publication' CHECK (act IN ('publication', 'draft')),
    draft_id     TEXT,
    draft_at     REAL,
    PRIMARY KEY (source_hash, tracker)
);

CREATE TABLE cross_seed_quota (
    date  TEXT    NOT NULL,  -- 'YYYY-MM-DD' (local date)
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (date)
);

CREATE TABLE download_marks (
    info_hash           TEXT PRIMARY KEY,
    started_emitted     INTEGER NOT NULL DEFAULT 0,
    last_threshold      INTEGER NOT NULL DEFAULT 0,   -- 0 | 25 | 50 | 75
    completed_emitted   INTEGER NOT NULL DEFAULT 0,
    updated_at          REAL NOT NULL DEFAULT (CAST(strftime('%s', 'now') AS REAL)),
    gone_announced INTEGER NOT NULL DEFAULT 0
    CHECK (gone_announced IN (0, 1))
);

CREATE TABLE followed_series (
    id                   INTEGER PRIMARY KEY,
    media_ref_json       TEXT    NOT NULL,
    title                TEXT    NOT NULL,
    active               INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    quality_profile_json TEXT,
    cadence_json         TEXT,
    added_at             INTEGER NOT NULL,
    poster_url TEXT,
    overview TEXT,
    year INTEGER,
    season_count INTEGER,
    kind TEXT NOT NULL DEFAULT 'show' CHECK (kind IN ('movie', 'show')),
    replace_owned INTEGER NOT NULL DEFAULT 0,
    series_status TEXT,
    original_title TEXT,
    scope TEXT NOT NULL DEFAULT 'follow' CHECK (scope IN ('follow', 'request')),
    removed_at INTEGER
);

CREATE TABLE ratio_state (
    tracker_name            TEXT    PRIMARY KEY,
    observed_ratio          REAL    NOT NULL DEFAULT 0.0,
    accumulated_seed_time_s INTEGER NOT NULL DEFAULT 0,
    hnr_count               INTEGER NOT NULL DEFAULT 0,
    updated_at              INTEGER NOT NULL
);

CREATE TABLE schema_version (version INTEGER PRIMARY KEY);

CREATE TABLE seed_obligation (
    id               INTEGER PRIMARY KEY,
    info_hash        TEXT    NOT NULL,
    source_tracker   TEXT    NOT NULL,
    dispatched_path  TEXT,
    min_seed_time_s  INTEGER NOT NULL,
    min_ratio        REAL    NOT NULL,
    added_at         INTEGER NOT NULL,
    satisfied_at     INTEGER,
    breached_at      INTEGER,
    released_at      INTEGER,
    absent_since     INTEGER,
    satisfied_by     TEXT CHECK (satisfied_by IN ('seedTime', 'ratio')),
    released_by      TEXT CHECK (released_by IN ('removedHere', 'goneFromClient')),
    breach_seen_at   INTEGER,
    cross_seed_of    TEXT,
    observed_ratio   REAL,
    observed_seed_time_s INTEGER,
    observed_at      INTEGER,
    -- Defense-in-depth for the HnR guard (T1): a negative floor would make the
    -- seedtime/ratio check trivially true in DeleteAuthority.may_delete.
    CHECK (min_seed_time_s >= 0 AND min_ratio >= 0)
);

CREATE TABLE staging_provenance (
    info_hash        TEXT PRIMARY KEY,
    followed_id      INTEGER,
    media_ref_json   TEXT,
    kind             TEXT CHECK (kind IN ('movie', 'episode', 'season')),
    ingest_path      TEXT,
    current_path     TEXT,
    scraped_ref_json TEXT,
    dispatch_path    TEXT,
    grabbed_at       INTEGER,
    ingested_at      INTEGER,
    scraped_at       INTEGER,
    dispatched_at    INTEGER,
    status           TEXT CHECK (status IN
                       ('grabbed', 'ingested', 'scraped', 'dispatched', 'reconciled')),
    resolution_state TEXT CHECK (resolution_state IN ('awaiting', 'resolved', 'dismissed')),
    decision_id      INTEGER,
    resolution_trigger TEXT,
    resolution_at    INTEGER,
    grab_run_uid     TEXT,
    ingest_run_uid   TEXT,
    scrape_run_uid   TEXT,
    dispatch_run_uid TEXT,
    reconstructed_at INTEGER,
    season INTEGER,
    episode INTEGER,
    estimated_stages TEXT,
    release_name TEXT
);

CREATE TABLE suggestion (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    provider     TEXT    NOT NULL,
    provider_id  TEXT    NOT NULL,
    kind         TEXT    NOT NULL CHECK (kind IN ('movie', 'show')),
    title        TEXT    NOT NULL,
    year         INTEGER,
    rating       REAL,
    poster       TEXT,
    reason       TEXT    NOT NULL CHECK (reason IN ('similar_to_owned', 'similar_to_followed')),
    seed_key     TEXT    NOT NULL,
    refreshed_at INTEGER NOT NULL,
    external_ids TEXT    NOT NULL DEFAULT '{}',
    UNIQUE (provider, provider_id, kind)
);

CREATE TABLE suggestion_seed (
    seed_key TEXT    PRIMARY KEY,
    asked_at INTEGER NOT NULL
);

CREATE TABLE tracker_health (
    tracker               TEXT    PRIMARY KEY,
    reachable             INTEGER NOT NULL DEFAULT 1 CHECK (reachable IN (0, 1)),
    unreachable_since     INTEGER,
    last_ok_at            INTEGER,
    last_failure_at       INTEGER,
    failure_kind          TEXT,
    auth_failures         INTEGER NOT NULL DEFAULT 0,
    first_auth_failure_at INTEGER,
    disabled_reason       TEXT    CHECK (disabled_reason IN ('identifierRefused', 'unreachable')),
    disabled_message      TEXT,
    disabled_since        INTEGER,
    ratio_alerted_at      INTEGER,
    updated_at            INTEGER NOT NULL
);

CREATE TABLE tracker_observation (
    tracker          TEXT    NOT NULL,
    observed_at      INTEGER NOT NULL,
    uploaded_bytes   INTEGER NOT NULL,
    downloaded_bytes INTEGER NOT NULL,
    ratio            REAL,
    ratio_infinite   INTEGER NOT NULL DEFAULT 0 CHECK (ratio_infinite IN (0, 1)),
    bonus            REAL,
    hnr_count        INTEGER,
    PRIMARY KEY (tracker, observed_at)
);

CREATE TABLE wanted (
    id              INTEGER PRIMARY KEY,
    followed_id     INTEGER REFERENCES followed_series(id) ON DELETE SET NULL,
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

CREATE TABLE wanted_candidate (
    wanted_id   INTEGER NOT NULL REFERENCES wanted(id) ON DELETE CASCADE,
    rank        INTEGER NOT NULL,
    provider    TEXT    NOT NULL,
    title       TEXT    NOT NULL,
    info_hash   TEXT,
    size_bytes  INTEGER NOT NULL,
    seeders     INTEGER NOT NULL,
    resolution  TEXT,
    source      TEXT,
    language    TEXT,
    score       INTEGER NOT NULL,
    season      INTEGER,
    episode     INTEGER,
    searched_at INTEGER NOT NULL,
    PRIMARY KEY (wanted_id, rank)
);

CREATE TABLE watch_state (
    key   TEXT PRIMARY KEY,
    value REAL NOT NULL
);

CREATE INDEX idx_provenance_current_path ON staging_provenance (current_path);

CREATE INDEX idx_provenance_resolution_state
  ON staging_provenance (resolution_state)
  WHERE resolution_state IS NOT NULL;

CREATE INDEX idx_seed_dispatched_path
    ON seed_obligation (dispatched_path)
    WHERE dispatched_path IS NOT NULL;

CREATE INDEX idx_wanted_pending
    ON wanted (status) WHERE status = 'pending';

-- The audit table as the chain left it: a marker per script that wrote one (014 wrote none, on purpose).
INSERT INTO schema_version (version) VALUES
    (1), (2), (3), (4), (5), (6), (7), (8), (9), (10),
    (11), (12), (13), (15), (16), (17), (18), (19), (20), (21),
    (22), (23), (24), (25), (26), (27), (28), (29), (30), (31),
    (32), (33), (34), (35), (36), (37);

PRAGMA user_version = 37;

COMMIT;
