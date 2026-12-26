-- 049: a stored candidate keeps whether its release is freeleech.
--
-- The tracker clients read the fact on every result and the search pass dropped it when it stored the
-- ranked candidates: the release picker named the tracker of a release and could not say whether taking it
-- spends ratio, a bonus of the score it shows (journeys of 2026-12-25).
--
-- Three values: 1 the tracker states it freeleech, 0 it states it counted, NULL it did not say. Unknown is
-- never free (the operator's ruling O-3 B, 2026-10-03): a reader that must not spend ratio reads NULL as
-- counted, and the picker shows nothing for it.
--
-- Additive: NULL on every existing row, whose fact was never kept. The next concluded search of a row
-- replaces its set and writes the fact.

BEGIN TRANSACTION;

ALTER TABLE wanted_candidate ADD COLUMN freeleech INTEGER;

INSERT OR IGNORE INTO schema_version(version) VALUES (49);
PRAGMA user_version = 49;

COMMIT;
