-- 031: cross-seed pairs, exclusions and the search clock.
--
-- Additive: three new tables, no existing one touched. ``cross_seed_history`` and ``cross_seed_quota``
-- stay and stay written, so an older process reads them as before. Hashes are lower case; timestamps
-- are unix epoch REAL seconds, as ``cross_seed_history``.
--
-- ``cross_seed_pair`` is what is known of one (origin torrent, other tracker). A pair never searched
-- has no row: « not searched » and « tracker without » are never stored.
--   * ``state``: the last attempt's outcome. NULL only while a first attempt is in progress.
--   * ``reason``: the contract's code of a refused or failed candidate.
--   * ``at``: when the state was taken (the injection, for a pair that ran); a stop keeps it.
--   * ``entry_hash``: the cross-seed's own client entry, while active.
--   * ``attempt_hash`` / ``attempt_at``: an injection in progress, written before it and cleared with
--     its outcome, so a killed process leaves something to settle.
--
-- ``cross_seed_exclusion`` is what the engine must leave alone. ``scope = 'pair'``: ``key`` is the
-- origin's hash and ``tracker`` the other tracker. ``scope = 'title'``: ``key`` is one title key
-- (``hash:<hash>`` or ``<kind>:<provider>:<id>``) and ``tracker`` is ''. The title rows written by one
-- exclusion share one ``excluded_at``: it is what lets the undo remove them all, asked from any of
-- their keys.
--
-- ``cross_seed_clock`` holds the one instant of the last search, so every process shares the delay.
--
-- Wrapped in one transaction (008/009/024/025/026/027/028/029/030 pattern) so the DDL and the
-- user_version bump commit together.

BEGIN TRANSACTION;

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
    PRIMARY KEY (source_hash, tracker)
);

CREATE TABLE cross_seed_exclusion (
    scope       TEXT NOT NULL CHECK (scope IN ('pair', 'title')),
    key         TEXT NOT NULL,
    tracker     TEXT NOT NULL,
    excluded_at REAL NOT NULL,
    PRIMARY KEY (scope, key, tracker)
);

CREATE TABLE cross_seed_clock (
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    last_search_at REAL    NOT NULL
);

INSERT OR IGNORE INTO schema_version(version) VALUES (31);
PRAGMA user_version = 31;

COMMIT;
