-- 035: a publication kept as a draft on its tracker.
--
-- ``cross_seed_publication`` is rebuilt, every row copied (SQLite cannot widen a CHECK in place, the
-- rebuild of 008/013/015):
--   * ``state`` also takes ``draft`` (the tracker keeps it, nothing is public) and ``draft_missing``
--     (it is no longer in the tracker's list: published or deleted on the site, only the person knows).
--   * ``act``: what was asked, a ``publication`` (every row before 035) or a ``draft``.
--   * ``draft_id``: the tracker's identifier of the draft.
--   * ``draft_at``: when the draft was sent. ``sent_at`` stays the date of a publication, NULL while a
--     draft; on ``draft_missing`` it is when the draft was first not found.
--
-- ``cross_seed_pair.upload_issue`` also takes ``drafts_full`` and ``draft_there``: the column is added
-- under another name, copied, dropped and renamed, every row kept.
--
-- Wrapped in one transaction (the pattern of 008 onwards) so the DDL and the user_version bump commit
-- together.

BEGIN TRANSACTION;

CREATE TABLE cross_seed_publication_new (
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

INSERT INTO cross_seed_publication_new
    (source_hash, tracker, state, info_hash, site_hash, site_id, title, sheet_digest, asked_by,
     prepared_at, sent_at, answered_at, followed_at)
SELECT source_hash, tracker, state, info_hash, site_hash, site_id, title, sheet_digest, asked_by,
       prepared_at, sent_at, answered_at, followed_at
FROM cross_seed_publication;

DROP TABLE cross_seed_publication;

ALTER TABLE cross_seed_publication_new RENAME TO cross_seed_publication;

ALTER TABLE cross_seed_pair ADD COLUMN upload_issue_widened TEXT CHECK (upload_issue_widened IN (
    'medium_unidentified', 'kind_unsupported', 'category_unknown', 'language_unknown', 'quality_unknown',
    'archive_files', 'forbidden_source', 'banned_team', 'several_seasons', 'file_too_large',
    'upload_key_missing', 'tracker_unsupported', 'sheet_changed', 'rules_unread', 'already_there',
    'conditions_changed', 'interrupted', 'drafts_full', 'draft_there'
));

UPDATE cross_seed_pair SET upload_issue_widened = upload_issue;

ALTER TABLE cross_seed_pair DROP COLUMN upload_issue;

ALTER TABLE cross_seed_pair RENAME COLUMN upload_issue_widened TO upload_issue;

INSERT OR IGNORE INTO schema_version(version) VALUES (35);
PRAGMA user_version = 35;

COMMIT;
