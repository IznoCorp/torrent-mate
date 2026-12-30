-- 022: what a track says of its language elsewhere than in the field every reader reads.
--
-- Matroska leaves a track's language out more often than not. The person who made the file wrote it in the track's
-- title, or in the newer language field (``LanguageIETF``) that the tools of today write alone. ``lang`` stays the
-- field as read, and what decides about a file reads it alone: these two are for what is shown.
--
-- A NULL title is one nobody looked for; a track with none holds ''. The enrich pass takes by itself a Matroska file
-- one of whose unnamed tracks holds a NULL title (``unread_videos.ENRICH_DUE_SQL``).

BEGIN TRANSACTION;

ALTER TABLE media_stream ADD COLUMN title TEXT;
ALTER TABLE media_stream ADD COLUMN lang_ietf TEXT;   -- the BCP 47 tag, e.g. 'en-US'; NULL when the file has none

INSERT INTO schema_version (version) VALUES (22);
PRAGMA user_version = 22;

COMMIT;
