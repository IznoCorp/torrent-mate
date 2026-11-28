-- The tunnels (K4b, DESIGN § 2.2): one RELEASE carried from its completion to its Plex match.
--
-- ``tunnel``             the release's state; its ``id`` is the opaque wire key of its journey and
--                        closure (ruling O-1 A). ``info_hash`` is NULL for a folder dropped in the
--                        staging by hand, unique otherwise; ``media_key`` is K3's ``AcquisitionKey``
--                        wire form, NULL until identified; ``chosen_at`` is the release's choice date.
-- ``tunnel_rung``        each rung a tunnel entered and left: the journey's times.
-- ``tunnel_block``       the blocks a tunnel was lifted from (BK2's trace); the open one is on the row.
-- ``closure_seen``       which account saw a closure (BK5): said once per account.
-- ``filed_release``      what release is in place per filed unit (ruling O-2 A); absent = older than
--                        anything. A film has no season nor episode: the unique index COALESCEs them.
-- ``reclassification``   where a staged medium was moved from, so it can be restored.
--
-- The closed sets are CHECKed: the states, the rungs, the block reasons (§ 2.5), the closure reasons
-- (§ 2.6), ``resumes``. Every child goes with its tunnel (``ON DELETE CASCADE``), a seen closure with
-- its account too. Times are epoch seconds, INTEGER. Additive: no existing table is touched; nothing
-- outside ``app/tunnels/`` reads these tables.
--
-- ``PRAGMA user_version`` inside the transaction: the tables and the version commit together.

BEGIN TRANSACTION;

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
    updated_at         INTEGER NOT NULL
);

CREATE UNIQUE INDEX tunnel_info_hash ON tunnel (info_hash) WHERE info_hash IS NOT NULL;
CREATE INDEX tunnel_state ON tunnel (state);
CREATE INDEX tunnel_wanted ON tunnel (wanted_id);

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

CREATE INDEX tunnel_block_tunnel ON tunnel_block (tunnel_id);

CREATE TABLE closure_seen (
    tunnel_id  TEXT NOT NULL REFERENCES tunnel(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    seen_at    INTEGER NOT NULL,
    PRIMARY KEY (tunnel_id, account_id)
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

CREATE UNIQUE INDEX filed_release_unit ON filed_release (media_key, COALESCE(season, -1), COALESCE(episode, -1));
CREATE INDEX filed_release_tunnel ON filed_release (tunnel_id);

CREATE TABLE reclassification (
    media_id  INTEGER NOT NULL,
    from_path TEXT NOT NULL,
    to_path   TEXT NOT NULL,
    at        INTEGER NOT NULL
);

PRAGMA user_version = 13;

COMMIT;
