-- 036: a pair's upload issue also takes ``audio_codec_unknown``.
--
-- The release's name gives no audio codec, a token C411 asks in every video name (« Le codec audio est
-- obligatoire »), and its tracks do not say it either. It is its own issue: ``quality_unknown`` says the
-- source and resolution are in doubt, which they are not.
--
-- ``cross_seed_pair.upload_issue`` is added under another name, copied, dropped and renamed, every row
-- kept (SQLite cannot widen a CHECK in place; the pattern of 035).
--
-- Wrapped in one transaction (the pattern of 008 onwards) so the DDL and the user_version bump commit
-- together.

BEGIN TRANSACTION;

ALTER TABLE cross_seed_pair ADD COLUMN upload_issue_widened TEXT CHECK (upload_issue_widened IN (
    'medium_unidentified', 'kind_unsupported', 'category_unknown', 'language_unknown', 'quality_unknown',
    'audio_codec_unknown', 'archive_files', 'forbidden_source', 'banned_team', 'several_seasons',
    'file_too_large', 'upload_key_missing', 'tracker_unsupported', 'sheet_changed', 'rules_unread',
    'already_there', 'conditions_changed', 'interrupted', 'drafts_full', 'draft_there'
));

UPDATE cross_seed_pair SET upload_issue_widened = upload_issue;

ALTER TABLE cross_seed_pair DROP COLUMN upload_issue;

ALTER TABLE cross_seed_pair RENAME COLUMN upload_issue_widened TO upload_issue;

INSERT OR IGNORE INTO schema_version(version) VALUES (36);
PRAGMA user_version = 36;

COMMIT;
