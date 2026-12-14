-- 033: cross-seed publications, and what a pair says of an upload.
--
-- Additive: one new table and two nullable columns on ``cross_seed_pair``, no row changed. Hashes are
-- lower case; timestamps are unix epoch REAL seconds.
--
-- ``cross_seed_publication`` holds one row per (origin torrent, tracker) ever asked to publish. It
-- outlives the pair, whose row every outcome replaces whole: it is what stops a second publication.
--   * ``state``: ``refused`` means known not to be online (the tracker refused it, or it stopped
--     before the sending).
--   * ``info_hash``: the hash TorrentMate built, NULL until it is.
--   * ``site_hash``: the tracker's own, when it differs.
--   * ``site_id``: the tracker's identifier, when it gives one.
--   * ``title``: the release name sent, NULL when the origin was gone before it could be read.
--   * ``sheet_digest``: the digest of the sheet the person read.
--   * ``asked_by``: the account.
--   * ``prepared_at`` / ``sent_at`` / ``answered_at`` / ``followed_at``: preparation, sending, the end
--     of the publication (accepted or refused), and the last question asked about it afterwards.
-- The ``.torrent`` itself is not stored: its announce URL carries the passkey.
--
-- ``cross_seed_pair.tracker_reason`` is the tracker's words on a refusal. ``upload_issue`` is why
-- TorrentMate itself sent nothing, a closed code.
--
-- Wrapped in one transaction (008/009/024/025/026/027/028/029/030/031/032 pattern) so the DDL and the
-- user_version bump commit together.

BEGIN TRANSACTION;

CREATE TABLE cross_seed_publication (
    source_hash  TEXT NOT NULL,
    tracker      TEXT NOT NULL,
    state        TEXT NOT NULL CHECK (state IN ('prepared', 'sending', 'unanswered', 'refused', 'sent', 'listed')),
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
    PRIMARY KEY (source_hash, tracker)
);

ALTER TABLE cross_seed_pair ADD COLUMN tracker_reason TEXT;

ALTER TABLE cross_seed_pair ADD COLUMN upload_issue TEXT CHECK (upload_issue IN (
    'medium_unidentified', 'kind_unsupported', 'category_unknown', 'language_unknown', 'quality_unknown',
    'archive_files', 'forbidden_source', 'banned_team', 'several_seasons', 'file_too_large',
    'upload_key_missing', 'tracker_unsupported', 'sheet_changed', 'rules_unread', 'already_there',
    'conditions_changed', 'interrupted'
));

INSERT OR IGNORE INTO schema_version(version) VALUES (33);
PRAGMA user_version = 33;

COMMIT;
