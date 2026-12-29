-- 059: two more reasons why a publication sends nothing.
--
-- A folder corrected into another film (« Corriger ») left its torrent published as the former one.
-- `correction_unfinished` says the correction is still under way, `other_medium_named` that the release's own name
-- says another medium than the one the library holds.
--
-- SQLite cannot widen a CHECK in place: `cross_seed_pair` is rebuilt with its rows. Nothing references it, and it
-- has no index beside its key.

BEGIN TRANSACTION;

CREATE TABLE cross_seed_pair_new (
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
        'medium_unidentified', 'correction_unfinished', 'other_medium_named', 'kind_unsupported',
        'category_unknown', 'language_unknown', 'quality_unknown', 'audio_codec_unknown', 'archive_files',
        'forbidden_source', 'banned_team', 'several_seasons', 'file_too_large', 'upload_key_missing',
        'tracker_unsupported', 'sheet_changed', 'rules_unread', 'already_there', 'conditions_changed',
        'interrupted', 'drafts_full', 'draft_there'
    )),
    PRIMARY KEY (source_hash, tracker)
);

INSERT INTO cross_seed_pair_new (
    source_hash, tracker, state, reason, candidate, via, at, stopped_at, stop_cause, entry_hash, attempt_hash,
    attempt_at, absent_since, tracker_reason, adopted, upload_issue
)
SELECT
    source_hash, tracker, state, reason, candidate, via, at, stopped_at, stop_cause, entry_hash, attempt_hash,
    attempt_at, absent_since, tracker_reason, adopted, upload_issue
FROM cross_seed_pair;

DROP TABLE cross_seed_pair;
ALTER TABLE cross_seed_pair_new RENAME TO cross_seed_pair;

INSERT OR IGNORE INTO schema_version(version) VALUES (59);
PRAGMA user_version = 59;

COMMIT;
