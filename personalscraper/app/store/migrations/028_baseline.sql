-- app.db — the application store's baseline, schema version 28 (k9 P17b).
--
-- It replaces the chain 001–028 (git keeps it; ``tests/fixtures/store_chains/app/`` holds a copy that the
-- schema-identity test runs against this script). The schema is the chain's head, object for object: the
-- same columns in the same order, the same CHECK constraints, the same indexes and trigger, and the rows
-- the chain seeded (the five roles, their rights, the two Plex starts). 028 is the chain's last
-- migration, which the preprod's and dev's stores took before this baseline replaced the chain.
--
-- A store that is neither empty nor at 28 is refused, never half-written (``core/sqlite/_migrate.py``).

BEGIN TRANSACTION;

CREATE TABLE account (
    id             TEXT PRIMARY KEY,             -- 'account-<uuid4 hex>'
    name           TEXT NOT NULL,
    email          TEXT NOT NULL,
    avatar         TEXT NOT NULL DEFAULT '',
    role_id        TEXT NOT NULL REFERENCES role(id),
    password_hash  TEXT,                         -- scrypt$N$r$p$salt$hash; NULL = no password
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL,
    sign_in_allowed INTEGER NOT NULL DEFAULT 1 CHECK (sign_in_allowed IN (0, 1)),
    demoted_from TEXT REFERENCES role(id) ON DELETE SET NULL,
    language TEXT NOT NULL DEFAULT 'fr' CHECK (language IN ('fr', 'en'))
);

CREATE TABLE account_notice (
    id          INTEGER PRIMARY KEY,
    account_id  TEXT    NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    code        TEXT    NOT NULL,
    params_json TEXT    NOT NULL,
    created_at  REAL    NOT NULL,
    read_at REAL
);

CREATE TABLE app_setting (
    key    TEXT PRIMARY KEY,                     -- e.g. 'plex.client_identifier'
    value  TEXT NOT NULL
);

CREATE TABLE closure_seen (
    tunnel_id  TEXT NOT NULL REFERENCES tunnel(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    seen_at    INTEGER NOT NULL,
    PRIMARY KEY (tunnel_id, account_id)
);

CREATE TABLE component_state (
    kind       TEXT NOT NULL CHECK (kind IN ('service', 'dependency')),
    id         TEXT NOT NULL,
    state      TEXT CHECK (state IN ('reachable', 'offline')),
    since      REAL,
    checked_at REAL NOT NULL,
    failures   INTEGER NOT NULL,
    PRIMARY KEY (kind, id)
);

CREATE TABLE configuration_boot (
    process      TEXT PRIMARY KEY,
    booted_at    REAL NOT NULL,
    digests_json TEXT NOT NULL
);

CREATE TABLE destructive_op (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL    NOT NULL,          -- epoch of the operation
    op       TEXT    NOT NULL,          -- 'overwrite' | 'delete' | 'metadata-refresh' | 'move'
    path     TEXT    NOT NULL,          -- the path acted on; for a move, the one before it
    actor    TEXT    NOT NULL,          -- 'dispatch' | 'disk-clean' | 'web:<account>' | ...
    detail   TEXT,                      -- context, as the actor worded it
    run_uid  TEXT                       -- the run it belongs to, when known
);

CREATE TABLE filed_release (
    media_key    TEXT NOT NULL,
    season       INTEGER,
    episode      INTEGER,
    tunnel_id    TEXT NOT NULL REFERENCES tunnel(id) ON DELETE CASCADE,
    info_hash    TEXT,
    release_name TEXT NOT NULL,
    chosen_at    INTEGER NOT NULL,
    filed_at     INTEGER NOT NULL
);

CREATE TABLE filed_release_history (
    media_key    TEXT NOT NULL,
    season       INTEGER,
    episode      INTEGER,
    tunnel_id    TEXT NOT NULL REFERENCES tunnel(id) ON DELETE CASCADE,
    info_hash    TEXT,
    release_name TEXT NOT NULL,
    chosen_at    INTEGER NOT NULL,
    filed_at     INTEGER NOT NULL,
    replaced_at  INTEGER NOT NULL
);

CREATE TABLE idempotency_record (
    account_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    operation TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    claim_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    status INTEGER,
    body BLOB,
    content_type TEXT,
    PRIMARY KEY (account_id, idempotency_key, operation)
);

CREATE TABLE notification_preference (
    account_id  TEXT    NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    type        TEXT    NOT NULL,
    enabled     INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    updated_at  REAL    NOT NULL,
    PRIMARY KEY (account_id, type)
);

CREATE TABLE pipeline_run (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_uid      TEXT    UNIQUE NOT NULL,
    trigger      TEXT    NOT NULL,           -- 'web' | 'cli' | 'safety_net' | ...
    dry_run      INTEGER NOT NULL DEFAULT 0,
    started_at   REAL    NOT NULL,
    ended_at     REAL,                       -- NULL while the run is open
    outcome      TEXT,                       -- 'running' | 'success' | 'error' | 'killed' | ...
    steps_json   TEXT,                       -- JSON array, one object per step
    error        TEXT,
    pid          INTEGER,
    kind         TEXT    NOT NULL DEFAULT 'pipeline',  -- 'pipeline' | 'maintenance'
    command      TEXT,                       -- the step or the maintenance action
    options_json TEXT,
    output_tail  TEXT,                       -- the last 64 KiB of the run's log
    error_code TEXT,
    error_params TEXT
);

CREATE TABLE plex_link (
    account_id        TEXT PRIMARY KEY REFERENCES account(id) ON DELETE CASCADE,
    plex_id           INTEGER NOT NULL UNIQUE,   -- plex.tv's stable id: the identity, never the e-mail
    plex_uuid         TEXT NOT NULL,
    plex_username     TEXT NOT NULL,
    server_access     TEXT NOT NULL CHECK (server_access IN ('owner', 'shared')),
    token_ciphertext  BLOB,                      -- Fernet; NULL = not kept, forgotten, or revoked
    token_stored_at   REAL,
    linked_at         REAL NOT NULL,
    last_sign_in_at   REAL
);

CREATE TABLE plex_pin (
    pin_id           INTEGER PRIMARY KEY,
    code             TEXT NOT NULL,
    nonce_hash       TEXT NOT NULL,              -- binds the PIN to the browser that started it
    created_at       REAL NOT NULL,
    expires_at       REAL,
    last_checked_at  REAL,
    consumed_at      REAL
);

CREATE TABLE push_subscription (
    id              INTEGER PRIMARY KEY,
    account_id      TEXT    NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    token           TEXT    NOT NULL UNIQUE,
    platform        TEXT    NOT NULL CHECK (platform IN ('android', 'ios', 'desktop', 'unknown')),
    user_agent      TEXT,
    created_at      REAL    NOT NULL,
    refreshed_at    REAL    NOT NULL,
    last_sent_at    REAL,
    last_outcome    TEXT,
    failure_count   INTEGER NOT NULL DEFAULT 0,
    revoked_at      REAL,
    revoked_reason  TEXT CHECK (revoked_reason IN ('token_dead', 'unregistered', 'signed_out', 'stale')),
    session_id INTEGER
);

CREATE TABLE reclassification (
    id        INTEGER PRIMARY KEY,
    medium    TEXT NOT NULL,
    media_id  TEXT NOT NULL,
    from_path TEXT NOT NULL,
    to_path   TEXT NOT NULL,
    at        INTEGER NOT NULL
);

CREATE TABLE role (
    id          TEXT PRIMARY KEY,                -- the seeds' ids, or 'role-<uuid4 hex>'
    name        TEXT,                            -- NULL = never renamed: the interface shows its id's translation
    kind        TEXT NOT NULL CHECK (kind IN ('admin', 'ordinary')),
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
INSERT INTO role (id, name, kind, created_at, updated_at) VALUES ('admin', NULL, 'admin', 0.0, 0.0);
INSERT INTO role (id, name, kind, created_at, updated_at) VALUES ('household', NULL, 'ordinary', 0.0, 0.0);
INSERT INTO role (id, name, kind, created_at, updated_at) VALUES ('plex-guest', NULL, 'ordinary', 0.0, 0.0);
INSERT INTO role (id, name, kind, created_at, updated_at) VALUES ('requester', NULL, 'ordinary', 0.0, 0.0);
INSERT INTO role (id, name, kind, created_at, updated_at) VALUES ('local-guest', NULL, 'ordinary', 0.0, 0.0);

CREATE TABLE role_right (
    role_id     TEXT NOT NULL REFERENCES role(id) ON DELETE CASCADE,
    right_name  TEXT NOT NULL,                   -- a Right member; checked by the service, not by SQL
    PRIMARY KEY (role_id, right_name)
);
INSERT INTO role_right (role_id, right_name) VALUES ('household', 'library.read');
INSERT INTO role_right (role_id, right_name) VALUES ('household', 'acquisition.request');
INSERT INTO role_right (role_id, right_name) VALUES ('household', 'acquisition.follow');
INSERT INTO role_right (role_id, right_name) VALUES ('household', 'acquisition.todo.view');
INSERT INTO role_right (role_id, right_name) VALUES ('household', 'acquisition.pilot.own');
INSERT INTO role_right (role_id, right_name) VALUES ('household', 'acquisition.pause.own');
INSERT INTO role_right (role_id, right_name) VALUES ('plex-guest', 'library.read');
INSERT INTO role_right (role_id, right_name) VALUES ('requester', 'library.read');
INSERT INTO role_right (role_id, right_name) VALUES ('requester', 'acquisition.request');
INSERT INTO role_right (role_id, right_name) VALUES ('requester', 'acquisition.follow');
INSERT INTO role_right (role_id, right_name) VALUES ('requester', 'acquisition.todo.view');
INSERT INTO role_right (role_id, right_name) VALUES ('requester', 'acquisition.pilot.own');
INSERT INTO role_right (role_id, right_name) VALUES ('requester', 'acquisition.pause.own');
INSERT INTO role_right (role_id, right_name) VALUES ('local-guest', 'library.read');

CREATE TABLE role_start (
    start       TEXT PRIMARY KEY CHECK (start IN ('plexHome', 'plexGuest')),
    role_id     TEXT NOT NULL REFERENCES role(id)
);
INSERT INTO role_start (start, role_id) VALUES ('plexHome', 'household');
INSERT INTO role_start (start, role_id) VALUES ('plexGuest', 'plex-guest');

CREATE TABLE run_lease (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    holder_pid INTEGER NOT NULL,
    holder_host TEXT NOT NULL,
    taken_at REAL NOT NULL,
    renewed_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    holder_kind TEXT NOT NULL DEFAULT 'supervisor' CHECK (holder_kind IN ('supervisor', 'command')),
    holder_command TEXT
);

CREATE TABLE run_request (
    uid TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('pipeline', 'rescrape', 'acquisition', 'tunnel', 'maintenance', 'job', 'cross_seed')),
    trigger TEXT NOT NULL,
    options_json TEXT NOT NULL,
    asked_by TEXT NOT NULL,
    asked_at REAL NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'settled')),
    admitted_at REAL,
    worker_pid INTEGER,
    heartbeat_at REAL,
    settled_at REAL,
    settlement TEXT CHECK (settlement IN ('success', 'error', 'killed', 'interrupted', 'abandoned')),
    wait_reason TEXT,
    child_pid INTEGER
);

CREATE TABLE schedule_state (
    job           TEXT PRIMARY KEY,
    last_boundary REAL NOT NULL,
    last_asked_at REAL,
    last_uid      TEXT
);

CREATE TABLE scrape_decision (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    staging_path    TEXT    UNIQUE NOT NULL,   -- NFC-normalized by the writer
    media_kind      TEXT    NOT NULL,           -- 'movie' | 'tvshow'
    extracted_title TEXT    NOT NULL,           -- title guessed from the folder name
    extracted_year  INTEGER,                    -- year guessed, NULL if none
    "trigger"       TEXT    NOT NULL,           -- 'below_threshold' | 'mid_band' | 'ambiguous'
    candidates_json TEXT    NOT NULL,           -- snapshot: top-5 scored candidates (JSON array)
    status          TEXT    NOT NULL DEFAULT 'pending',  -- 'pending' | 'resolved' | 'dismissed' | 'superseded'
    resolution_json TEXT,                       -- {provider, provider_id, via, ...}
    run_uid         TEXT,                       -- run that enqueued (or last refreshed) the row
    created_at      REAL    NOT NULL,
    updated_at      REAL    NOT NULL,
    resolved_at     REAL,                       -- NULL until resolved
    settled_by      TEXT CHECK (settled_by IN ('operator', 'engine'))
);

CREATE TABLE session (
    id            INTEGER PRIMARY KEY,
    account_id    TEXT NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    token_hash    TEXT NOT NULL UNIQUE,          -- sha256 hex of the cookie value; the value is never stored
    created_at    REAL NOT NULL,
    expires_at    REAL NOT NULL,
    last_seen_at  REAL NOT NULL,
    revoked_at    REAL,
    user_agent    TEXT
);

CREATE TABLE suggestion_rejection (
    account_id  TEXT NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    provider    TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('movie', 'show')),
    rejected_at REAL NOT NULL,
    PRIMARY KEY (account_id, provider, provider_id, kind)
);

CREATE TABLE tunnel (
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
    closure_reason     TEXT CHECK (closure_reason IN ('torrent_removed', 'files_absent', 'superseded')),
    closed_at          INTEGER,
    closure_winner     TEXT,
    created_at         INTEGER NOT NULL,
    updated_at         INTEGER NOT NULL,
    folder_left_at INTEGER,
    filed_path TEXT,
    folder_taken_by TEXT,
    carried_json TEXT
);

CREATE TABLE tunnel_block (
    tunnel_id    TEXT NOT NULL REFERENCES tunnel(id) ON DELETE CASCADE,
    rung         TEXT NOT NULL CHECK (rung IN (
        'ingest', 'sort', 'clean', 'scrape', 'cleanup', 'enforce', 'verify', 'trailers', 'dispatch', 'plex'
    )),
    reason       TEXT NOT NULL CHECK (reason IN (
        'ratio_below_threshold', 'insufficient_space', 'content_missing', 'library_full',
        'tracker_unreachable', 'provider_unreachable', 'plex_unreachable', 'client_unreachable',
        'identity_pending', 'plex_match', 'step_error'
    )),
    details_json TEXT NOT NULL,
    blocked_at   INTEGER NOT NULL,
    resumed_at   INTEGER NOT NULL
);

CREATE TABLE tunnel_rung (
    tunnel_id  TEXT NOT NULL REFERENCES tunnel(id) ON DELETE CASCADE,
    rung       TEXT NOT NULL CHECK (rung IN (
        'ingest', 'sort', 'clean', 'scrape', 'cleanup', 'enforce', 'verify', 'trailers', 'dispatch', 'plex'
    )),
    state      TEXT NOT NULL CHECK (state IN ('running', 'done', 'blocked')),
    entered_at INTEGER NOT NULL,
    left_at    INTEGER,
    PRIMARY KEY (tunnel_id, rung, entered_at)
);

CREATE UNIQUE INDEX account_email ON account(lower(email));

CREATE INDEX account_notice_account ON account_notice (account_id, created_at);

CREATE INDEX filed_release_history_medium ON filed_release_history (media_key);

CREATE INDEX filed_release_history_tunnel ON filed_release_history (tunnel_id);

CREATE INDEX filed_release_tunnel ON filed_release (tunnel_id);

CREATE UNIQUE INDEX filed_release_unit ON filed_release (media_key, COALESCE(season, -1), COALESCE(episode, -1));

CREATE INDEX idempotency_record_created ON idempotency_record (created_at);

CREATE INDEX idx_destructive_op_ts ON destructive_op(ts);

CREATE INDEX idx_pipeline_run_kind ON pipeline_run(kind);

CREATE INDEX idx_pipeline_run_open_command ON pipeline_run (command) WHERE ended_at IS NULL;

CREATE INDEX idx_pipeline_run_started ON pipeline_run(started_at);

CREATE INDEX idx_scrape_decision_status ON scrape_decision(status);

CREATE INDEX push_subscription_account ON push_subscription(account_id) WHERE revoked_at IS NULL;

CREATE INDEX push_subscription_session ON push_subscription(session_id) WHERE revoked_at IS NULL;

CREATE UNIQUE INDEX role_admin_kind ON role(kind) WHERE kind = 'admin';

CREATE INDEX run_request_state_asked ON run_request (state, asked_at);

CREATE INDEX session_account ON session(account_id) WHERE revoked_at IS NULL;

CREATE INDEX tunnel_block_tunnel ON tunnel_block (tunnel_id);

CREATE UNIQUE INDEX tunnel_info_hash ON tunnel (info_hash) WHERE info_hash IS NOT NULL AND state != 'closed';

CREATE INDEX tunnel_state ON tunnel (state);

CREATE INDEX tunnel_wanted ON tunnel (wanted_id);

CREATE TRIGGER push_subscription_signed_out
AFTER UPDATE OF revoked_at ON session
WHEN NEW.revoked_at IS NOT NULL
BEGIN
    UPDATE push_subscription SET revoked_at = NEW.revoked_at, revoked_reason = 'signed_out'
    WHERE session_id = NEW.id AND revoked_at IS NULL;
END;

PRAGMA user_version = 28;

COMMIT;
